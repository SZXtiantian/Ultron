"""Read-only planning on calibrated LADDER camera artifacts, in base-frame metres."""
import json
from pathlib import Path
import uuid

import cv2
import numpy as np

from ladder_geometry import (Detection, fit_box, nearest_blob, grasp_sections, reach_windows,
                             release_point, LIFT_M, MIN_ABOVE_SUPPORT_M, PLACE_CLEARANCE_M)


class Scene:
    def __init__(self, xyz):
        self.points = xyz[np.isfinite(xyz).all(axis=2)]
        if len(self.points) < 24:
            raise ValueError('insufficient_scene_depth')

    def column_top(self, centres, radius, missing):
        from scipy.spatial import cKDTree
        if not hasattr(self, '_columns'):
            self._columns=cKDTree(self.points[:,:2])
            self._height_cache={}
        heights = []
        for xy in centres:
            key=(float(xy[0]),float(xy[1]),float(radius))
            if key in self._height_cache:
                heights.append(self._height_cache[key])
                continue
            idx=self._columns.query_ball_point(xy,radius+1e-7)
            subset=self.points[idx]
            z=subset[np.linalg.norm(subset[:,:2]-xy,axis=1)<radius,2]
            if len(z)>=3:
                self._height_cache[key]=float(np.percentile(z,90))
            heights.append(self._height_cache.get(key,missing))
        return np.asarray(heights)


def measure(store, params, image, xyz, segment):
    frame = store / params['before']
    region = params['target']
    mask = segment(image, region)
    x, y = region['pixel']
    finite = np.isfinite(xyz).all(axis=2)
    if not finite[y,x] or (mask & finite).sum()<24:
        raise ValueError('insufficient_instance_depth')
    points = nearest_blob(xyz[mask & finite], xyz[y,x,:2])
    ring = cv2.dilate(mask.astype('uint8'), np.ones((13,13), 'uint8')).astype(bool) & ~mask & finite
    if ring.sum()<24 or len(points)<24:
        raise ValueError('support_or_foreground_unobserved')
    z = xyz[ring,2]
    hist, edges = np.histogram(z, bins=min(256,max(10,int(np.ptp(z)/.005)+1)))
    peak = np.argmax(hist)
    band = z[(z>=edges[peak]) & (z<=edges[peak+1])]
    support = float(np.median(band))
    if np.percentile(points[:,2],90) < support:
        raise ValueError('foreground_below_inferred_support')
    center, extent, yaw = fit_box(points,support)
    key = uuid.uuid4().hex
    folder = frame / ('instance-'+key)
    folder.mkdir(mode=0o700)
    if not cv2.imwrite(str(folder/'mask.png'),mask.astype('uint8')*255):
        raise OSError('mask_write_failed')
    np.save(folder/'points.npy', points.astype('float32'), allow_pickle=False)
    stamp = json.loads((frame/'metadata.json').read_text())
    info = dict(status='PASS', instance_id=key,object_id=uuid.uuid4().hex, observation_id=params['before'], name=region['name'],
                region=region, center_m=center.tolist(), extent_m=extent.tolist(), yaw_rad=yaw,
                support_z_m=support, frame_id='base', acquired_at=stamp['acquired_at'], step=stamp['step'],
                mask_ref=f"{frame.name}/{folder.name}/mask.png", point_cloud_ref=f"{frame.name}/{folder.name}/points.npy",
                method=getattr(segment,'backend','seeded_grabcut')+'_rgbd', quality=dict(points=len(points), mask_pixels=int(mask.sum()),
                    valid_depth_fraction=float(finite[mask].mean()), support_band_fraction=len(band)/len(z),
                    identity='image_region_supplied_by_caller'))
    return info


def write_instance(store,info):
    path=store/info['observation_id']/('instance-'+info['instance_id'])/'instance.json'
    # The LADDER sensor worker runs on Linux. Serialize publication only in this camera frame.
    import fcntl, os
    fd=os.open(path.parent.parent,os.O_RDONLY)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX)
        for previous in path.parent.parent.glob('instance-*/instance.json'):
            if previous==path:continue
            prior=json.loads(previous.read_bytes())
            if prior.get('object_id')!=info['object_id']:continue
            mask=cv2.imread(str(store/info['mask_ref']),0)>0
            other=cv2.imread(str(store/prior['mask_ref']),0)>0
            if (mask & other).sum()<.80*(mask | other).sum():
                raise ValueError('ambiguous_object_track_in_current_frame')
        temp=path.with_suffix('.tmp')
        temp.write_text(json.dumps(info));temp.replace(path)
    finally:
        os.close(fd)
    return info


def associate_region(store,info,tracks,image,xyz,load):
    """Recover prior identity when a new region explicitly localizes the same surface."""
    from instance_tracking import project_track
    stamp=json.loads((store/info['observation_id']/'metadata.json').read_text())
    current=cv2.imread(str(store/info['mask_ref']),0)>0
    seen=set()
    matches=[]
    for track in tracks:
        # Names are descriptions; the mask, current depth and unique predicted track establish identity.
        stable=track.get('object_id') or track['instance_id']
        if stable in seen:continue
        seen.add(stable)
        try:
            _,source=detection(store,track['observation_id'],track['instance_id'])
            if source['observation_id']==info['observation_id']:
                earlier=cv2.imread(str(store/source['mask_ref']),0)
                if earlier is None:continue
                union=np.count_nonzero(current|(earlier>0))
                if np.count_nonzero(current&(earlier>0))<.80*union:continue
                evidence={'same_frame_mask_iou':np.count_nonzero(current&(earlier>0))/union}
            else:
                region,evidence=project_track(store,source,image,xyz,stamp,load,track.get("carry"))
                x,y=region['pixel']
                if not current[y,x]:continue
                lx,ty,rx,by=region['bounds']
                if current[ty:by+1,lx:rx+1].sum()<.65*current.sum():continue
        except (ValueError,KeyError,OSError,cv2.error):
            continue
        matches.append((stable,source,evidence))
    if len(matches)==1:
        stable,source,evidence=matches[0]
        info.update(object_id=stable,association=evidence,source_observation_id=source['observation_id'],
                    source_instance_id=source['instance_id'])
        info['quality']['identity']='measured_region_matches_owned_track'
    elif matches:
        raise ValueError('ambiguous_object_track')
    return info


def resolve_instance(store, frame, key, tracks, image, xyz, load, segment):
    import re
    from instance_tracking import project_track
    if not isinstance(key,str) or not re.fullmatch('[0-9a-f]{32}',key):
        raise ValueError('invalid_instance_or_object_id')
    if (store/frame/('instance-'+key)/'instance.json').is_file():
        return detection(store,frame,key)
    track=next((r for r in tracks if key in (r['instance_id'],r.get('object_id'))),None)
    if not track:raise ValueError('object_reference_not_in_owned_history')
    old=track['observation_id']
    _,source=detection(store,old,track['instance_id'])
    if old==frame:return detection(store,frame,track['instance_id'])
    stamp=json.loads((store/frame/'metadata.json').read_text())
    from instance_tracking import stationary_mask
    stationary=None if track.get('carry') else stationary_mask(store,source,image,xyz,stamp,load)
    if stationary is None:
        if track.get('stationary_only'):raise ValueError('released_surface_unconfirmed')
        region,association=project_track(store,source,image,xyz,stamp,load,track.get("carry"))
        info=measure(store,dict(before=frame,target=region),image,xyz,segment)
    else:
        mask,association=stationary
        y,x=np.unravel_index(cv2.distanceTransform(mask.astype('uint8'),cv2.DIST_L2,5).argmax(),mask.shape)
        region=dict(source['region'],pixel=[int(x),int(y)])
        info=measure(store,dict(before=frame,target=region),image,xyz,lambda *_:mask)
        info['method']='registered_rgbd_continuity'
    info.update(object_id=source.get('object_id',source['instance_id']),association=association,
                source_instance_id=source['instance_id'],source_observation_id=old)
    write_instance(store,info)
    return detection(store,frame,info['instance_id'])


def pickup_body(item,info):
    """Don't extrude a tabletop load down the far side of the table.

    Only separate disconnected depth returns at pickup. Raw detections, the
    stationary scene, and measured in-hand surfaces remain untouched.
    """
    from dataclasses import replace
    support=info.get('support_z_m')
    if support is None:return item
    z=item.points_m[:,2]
    tol=.005  # measured TCP resolution, metres
    low=support-tol
    # A few pixels of a distant foreground occluder can sit in the mask.
    # Never clip continuous peaks, large components, or an uncertain support.
    heights=np.sort(z)
    high=np.inf
    for i in np.flatnonzero(np.diff(heights)>max(2*tol,item.extent_m[2])):
        if heights[i]>=item.top_m and len(z)-i-1<24:
            high=heights[i]
            break
    keep=(z>=low)&(z<=high)
    if keep.all() or keep.sum()<24 or (~keep).sum()>=24:return item
    # Isolated returns below a measured support remain external even
    # when edge pixels interpolate between the tabletop and background.
    return replace(item,points_m=item.points_m[keep])


def detection(store, frame, key):
    if len(key)!=32 or any(c not in '0123456789abcdef' for c in key):
        raise ValueError('invalid_instance_id')
    folder = store / frame / ('instance-'+key)
    if not (folder/'instance.json').is_file():
        # A stable identity may only resolve through an actual segmentation in this same frame.
        matches=[f.parent for f in (store/frame).glob('instance-*/instance.json')
                 if json.loads(f.read_text()).get('object_id')==key]
        if len(matches)!=1:raise ValueError('expected_unique_instance_in_current_observation')
        folder=matches[0]
    info = json.loads((folder/'instance.json').read_text())
    points = np.load(folder/'points.npy', allow_pickle=False)
    return Detection(info['name'],np.asarray(info['center_m']),np.asarray(info['extent_m']),
                     info['yaw_rad'],float(np.percentile(points[:,2],90)),points), info


def support_surface(obj, dst, *, contact=None):
    """Fit the local visible support outside the payload's projected footprint."""
    hull=cv2.convexHull(obj.points_m[:,:2].astype('float32'))
    samples=dst.points_m[::max(1,len(dst.points_m)//4000)]
    distance=np.asarray([cv2.pointPolygonTest(hull,tuple(map(float,p)),True) for p in samples[:,:2]])
    ring=samples[(distance<-.003)&(distance>-max(.025,float(obj.extent_m[1])))]
    if len(ring)<24:return None
    xy=ring[:,:2]-obj.center_m[:2]
    if cv2.pointPolygonTest(cv2.convexHull(xy.astype('float32')),(0.,0.),False)<0:return None
    design=np.column_stack((xy,np.ones(len(ring))))
    valid=np.ones(len(ring),dtype=bool)
    for _ in range(3):
        if valid.sum()<24 or valid.mean()<.6:return None
        fit,_,rank,_=np.linalg.lstsq(design[valid],ring[valid,2],rcond=None)
        if rank!=3:return None
        error=np.abs(ring[:,2]-design@fit)
        valid=error<=max(.002,2.5*np.median(error[valid]))
    if valid.sum()<24 or valid.mean()<.6 or np.percentile(error[valid],90)>.003:return None
    if cv2.pointPolygonTest(cv2.convexHull(xy[valid].astype('float32')),(0.,0.),False)<0:return None
    gaps=obj.points_m[:,2]-(obj.points_m[:,:2]-obj.center_m[:2])@fit[:2]-fit[2]
    if contact is not None:
        contact['near_floor']=int(np.count_nonzero(abs(gaps)<=.006))
    return float(np.percentile(gaps,2))


def placement_candidate(scene, obj, dst, model, yaw):
    first=release_point(scene,dst,obj.extent_m[:2])
    angle=dst.yaw_rad
    basis=np.array([[np.cos(angle),-np.sin(angle)],[np.sin(angle),np.cos(angle)]])
    relative=obj.yaw_rad-angle
    c,s=abs(np.cos(relative)),abs(np.sin(relative))
    half=.5*np.array([[c,s],[s,c]])@obj.extent_m[:2]
    available=.5*dst.extent_m[:2]-half
    if np.any(available<=0):raise ValueError('insufficient_destination_extent')
    offsets=np.array([[x,y] for x in np.linspace(-1,1,5) for y in np.linspace(-1,1,5)])
    xy=dst.center_m[:2]+(offsets*available)@basis.T
    if np.all(np.abs((first[:2]-dst.center_m[:2])@basis)<=available):
        xy=np.vstack((first[:2],xy))
    # Only sectors fully contained in the measured destination footprint may be proposed.
    hull=cv2.convexHull(dst.points_m[:,:2].astype('float32'))
    corners=np.array([[-1,-1],[-1,1],[1,-1],[1,1]])*half
    radius=max(PLACE_CLEARANCE_M,.5*min(obj.extent_m[:2]))
    top=scene.column_top(xy,radius,np.nan)
    if not np.isfinite(top).any():raise ValueError('unobserved_release_column')
    piled=np.maximum(top-np.nanmedian(top),0.)
    rank=np.lexsort((np.linalg.norm(xy-dst.center_m[:2],axis=1),np.round(piled/PLACE_CLEARANCE_M)))
    for idx in rank:
        if not np.isfinite(top[idx]):continue
        if any(cv2.pointPolygonTest(hull,tuple(map(float,p)),False)<0 for p in xy[idx]+corners@basis.T):continue
        z=top[idx]+.5*obj.extent_m[2]+MIN_ABOVE_SUPPORT_M
        release=[*xy[idx],z]
        for lift in (LIFT_M, max(PLACE_CLEARANCE_M,.5*obj.extent_m[2]+PLACE_CLEARANCE_M)):
            above=[*xy[idx],z+lift]
            orientation=model.select([release,above],yaw,max_pitch=np.arctan2(MIN_ABOVE_SUPPORT_M,radius)) if model else None
            if orientation:
                return release,above,orientation
    raise ValueError('no_observed_contained_release_candidate_with_confirmed_reach')


def confirm_recovery_pose(stamp, prior):
    if not prior:return
    from scipy.spatial.transform import Rotation
    sample=stamp['proprioception']
    flange=np.asarray(sample['flange_pose_base'])
    tip=flange[:3,3]+flange[:3,:3]@np.asarray(sample['flange_tip_offset'])
    attitude=Rotation.from_matrix(flange[:3,:3])*Rotation.from_quat(prior['orientation_xyzw']).inv()
    if np.linalg.norm(tip-np.asarray(prior['position_m']))>.005 or attitude.magnitude()>.015:
        raise ValueError('post_motion_pose_disagrees_with_current_observation')


def rejected_contact(choice,obj,stable,rejected,resolution=.005):
    for old in rejected:
        if not stable or old.get('object_id')!=stable:continue
        if np.linalg.norm(np.asarray(old['position_m'])-choice['position_m'])<=resolution:return True
        if old.get('axis_yaw_rad') is None or old.get('width_m') is None:continue
        if obj.extent_m[0]<1.5*obj.extent_m[1]:continue
        alignment=np.cos(obj.yaw_rad-old['axis_yaw_rad'])
        # A nearly unchanged elongated object has a usable local contact coordinate.
        # Reconsider it when orientation or measured contact width changed substantially.
        if abs(alignment)<np.cos(np.pi/12) or abs(old['width_m']-choice['width_m'])>resolution:continue
        if abs(choice['axis_fraction']-np.sign(alignment)*old['axis_fraction'])*obj.extent_m[0]<=resolution:return True
    return False


def protected_points(path,xyz,*,exclude=None):
    protected=np.zeros(xyz.shape[:2],dtype=bool)
    for file in path.glob('instance-*/mask.png'):
        if exclude and file.parent.name=='instance-'+exclude:continue
        mask=cv2.imread(str(file),0)
        if mask is None or mask.shape!=protected.shape:raise ValueError('invalid_scene_mask')
        protected|=mask>0
    return xyz[protected & np.isfinite(xyz).all(2)]


def _recovery_fits(source,current,yaw,resolution,pixel,coverage):
    """Detached body: estimate a rigid transform from the two observations only."""
    from scipy.spatial import cKDTree
    from scipy.spatial.transform import Rotation
    # Match the spatial error scale used by SWS retention, not its verdict.
    tolerance=max(2*resolution,4*pixel)
    def sample(points):
        _,idx=np.unique(np.rint(points/(2*pixel)),axis=0,return_index=True)
        return np.asarray(points[idx],float)
    a,b=sample(source),sample(current)
    if min(len(a),len(b))<24:return []
    def basis(x):
        _,s,v=np.linalg.svd(x-x.mean(0),full_matrices=False)
        if s[1]/np.sqrt(len(x))<pixel:return
        v[2]=np.cross(v[0],v[1])
        return v
    left,right=basis(a),basis(b)
    if left is None or right is None:return []
    # Signed principal axes plus the measured tabletop headings. Explore
    # opposite ends explicitly; an unresolved reversal must not pick a pose.
    seeds=[right.T@np.diag(sign)@left for sign in
           ((1,1,1),(-1,-1,1),(1,-1,-1),(-1,1,-1))]
    seeds.extend(Rotation.from_euler('z',[yaw,yaw+np.pi]).as_matrix())
    tree=cKDTree(b)
    inverse=cKDTree(a)
    fits=[]
    for r in seeds:
        t=b.mean(0)-r@a.mean(0)
        for _ in range(16):
            placed=a@r.T+t
            dist,indices=tree.query(placed)
            good=dist<=min(tolerance,max(2*pixel,np.quantile(dist,coverage)))
            if good.sum()<24:break
            x,y=a[good],b[indices[good]]
            dist,j=inverse.query((b-t)@r)
            good=dist<=min(tolerance,max(2*pixel,np.quantile(dist,coverage)))
            x,y=np.vstack([x,a[j[good]]]),np.vstack([y,b[good]])
            mx,my=x.mean(0),y.mean(0)
            u,_,v=np.linalg.svd((x-mx).T@(y-my))
            if np.linalg.det(v.T@u.T)<0:v[-1]*=-1
            last=x@r.T+t
            r=v.T@u.T
            t=my-r@mx
            if np.max(np.linalg.norm(x@r.T+t-last,axis=1))<pixel/10:break
        moved=a@r.T+t
        da=tree.query(moved)[0]
        db=inverse.query((b-t)@r)[0]
        residual=float(np.sqrt(np.mean(np.minimum(np.r_[da,db],tolerance)**2)))
        fits.append((residual,r,t,da,db))
    fits.sort(key=lambda f:f[0])
    def distributed(p,d,axes):
        matched=p[d<=tolerance]
        if len(matched)<24:return False
        projected=p@axes[:2].T
        return bool(np.all(np.ptp(matched@axes[:2].T,axis=0)>=coverage*np.ptp(projected,axis=0)))
    return [(e,r,t,float(np.mean(da<=tolerance)),float(np.mean(db<=tolerance)))
            for e,r,t,da,db in fits if e<=resolution
            and min(np.mean(da<=tolerance),np.mean(db<=tolerance))>=coverage
            and distributed(a,da,left) and distributed(b,db,right)]


def _recovery_projection(points,k,tf):
    """One closest predicted return per native camera ray."""
    camera=(points-tf[:3,3])@tf[:3,:3]
    if not np.isfinite(camera).all() or np.any(camera[:,2]<=0):return
    u,v=np.rint((camera@k.T)[:,:2]/camera[:,2,None]).astype(int).T
    # Keep out-of-view samples as unknown evidence, not negative indices.
    index=np.column_stack((v,u))
    order=np.argsort(camera[:,2])
    _,first=np.unique(index[order],axis=0,return_index=True)
    keep=order[first]
    return u[keep],v[keep],camera[keep,2],points[keep]


def _recovery_depth(projection,depth,mask,hidden,tolerance):
    u,v,predicted,_=projection
    inside=(u>=0)&(v>=0)&(u<depth.shape[1])&(v<depth.shape[0])
    u,v=np.where(inside,u,0),np.where(inside,v,0)
    observed=depth[v,u]
    valid=inside&np.isfinite(observed)&(observed>0)
    foreground=inside&mask[v,u]
    covered=valid&foreground
    robot=valid&hidden
    occluded=robot|(valid&(observed<predicted-tolerance))
    match=covered&~occluded&(np.abs(observed-predicted)<=tolerance)
    mismatch=valid&~match&~occluded
    n=len(u)
    union=int(mask.sum())+int(inside.sum())-int(foreground.sum())
    return dict(projected_points=n,valid_points=int(valid.sum()),out_of_view=int((~inside).sum()),
                arm_occluded_points=int(robot.sum()),confirmed_fraction=float(match.mean()),
                matched_point_count=int(match.sum()),occluded_points=int(occluded.sum()),
                mismatch_points=int(mismatch.sum()),unknown_points=int((~valid).sum()),
                projected_coverage=float(covered.mean()),
                depth_inlier_ratio=float(match.sum()/valid.sum()) if valid.any() else None,
                mask_iou=float(foreground.sum()/union) if union else None,occlusion_ratio=float(occluded.mean()),
                unknown_ratio=float((~valid).mean()),depth_tolerance_m=tolerance)


def recovery_visibility(source,current,depth,k,tf,mask,hidden,yaw,resolution,coverage):
    """Compare a grip-bound snapshot with a detached, current instance.
    Output is observation quality only. It grants no motion or release.
    """
    from time import perf_counter
    from scipy.spatial.transform import Rotation
    start=perf_counter()
    evidence=dict(status='UNKNOWN',pose_confidence='insufficient',registration_residual=None,
                  projected_coverage=None,depth_inlier_ratio=None,mask_iou=None,
                  occlusion_ratio=None,unknown_ratio=None,matched_point_count=0,
                  projection_ms=0.,matching_ms=0.)
    if (min(len(source),len(current))<24 or depth.ndim!=2 or mask.shape!=depth.shape
            or k.shape!=(3,3) or tf.shape!=(4,4) or not 0<resolution or not 0<coverage<=1
            or not np.isfinite(k).all() or min(k[0,0],k[1,1])<=0
            or not np.isfinite(tf).all() or np.linalg.det(tf[:3,:3])<=0
            or not np.allclose(tf[:3,:3].T@tf[:3,:3],np.eye(3),atol=1e-5)
            or not np.isfinite(source).all() or not np.isfinite(current).all()):
        return dict(evidence,reason='missing_geometry_or_calibration')
    pixel=float(np.median((current-tf[:3,3])@tf[:3,2])/min(k[0,0],k[1,1]))
    if pixel<=0 or pixel>resolution:return dict(evidence,reason='unresolved_sensor_scale')
    fits=_recovery_fits(source,current,yaw,resolution,pixel,coverage)
    evidence.update(registration_ms=(perf_counter()-start)*1000,pixel_m=pixel,
                    reason='insufficient_registration',hypotheses=[])
    # Distinguish a reversed/tilted pose by *measured* contradictory rays.
    # Invalid or occluded rays do not disprove a competing hypothesis.
    tolerance=max(2*resolution,4*pixel)
    accepted=None
    plausible=[]
    for err,r,t,forward,reverse in fits:
        then=perf_counter()
        moved=source@r.T+t
        projection=_recovery_projection(moved,k,tf)
        evidence['projection_ms']+=(perf_counter()-then)*1000
        if projection is None:continue
        then=perf_counter()
        sample=_recovery_depth(projection,depth,mask,hidden(projection[3]),tolerance)
        evidence['matching_ms']+=(perf_counter()-then)*1000
        matched=sample['matched_point_count']
        n=sample['projected_points']
        # Reuse the recovery coverage requirement on predicted rays. Keep
        # out-of-frame and missing samples in the denominator.
        enough=matched>=max(24,coverage*n)
        possible=matched>=coverage*(matched+sample['mismatch_points'])
        if possible:plausible.append((err,moved))
        evidence['hypotheses'].append(dict(residual_m=err,matches=matched,rays=n,possible=bool(possible)))
        if evidence['registration_residual'] is None or (enough and accepted is None):
            evidence.update(sample,registration_residual=err,source_inliers=forward,
                            current_inliers=reverse,rotation_xyzw=Rotation.from_matrix(r).as_quat().tolist(),
                            translation_m=t.tolist(),reason='insufficient_visible_surface')
        if enough and accepted is None:accepted=err,moved
    if accepted is None:return evidence
    err,moved=accepted
    for alternate,points in plausible:
        if alternate<=err+pixel and np.max(np.linalg.norm(moved-points,axis=1))>tolerance:
            return dict(evidence,pose_confidence='ambiguous',reason='ambiguous_registration')
    return dict(evidence,status='PASS',pose_confidence='resolved',reason='observed_registered_surface')


def _recovery_identity(source,current,frame):
    return bool(current and source.get('object_id') and current['object_id']==source['object_id']
                and source['name']==current['name'] and current['frame_id']==source['frame_id']=='base'
                and current['observation_id']==frame['artifact_id'] and current['step']==frame['step']
                and source['step']<current['step'] and source['observation_id']!=frame['artifact_id'])


def local_retreat(store, params, load):
    """Read-only, empty-hand recovery check. Never remove the failed target from collision data."""
    from scipy.spatial.transform import Rotation
    from control_cost import interpolation_steps
    from ladder_kinematics import WidowXModel
    from observed_collision import ObservedCollision
    from contact_quality import _sample_record
    from time import perf_counter
    started=perf_counter()
    f=params['frame']
    path=store/f['artifact_id']
    meta=json.loads((path/'metadata.json').read_text())
    state=meta['proprioception']
    if (meta['episode_id']!=f['episode_id'] or meta['step']!=f['step']
            or not np.allclose(state['joint_positions_rad'],f['joint_positions_rad'])):
        raise ValueError('stale_recovery_pose')
    _,xyz=load(path)
    if xyz is None:raise ValueError('missing_depth')
    ik=WidowXModel(params['urdf'],state)
    opening=ik.opening_fraction
    if opening is None:raise ValueError('unknown_jaw_geometry')
    arm=ObservedCollision(ik.urdf,ik,Scene(xyz),np.empty((0,3)),protected=protected_points(path,xyz))
    start=np.array(f['tcp_position_m'])
    quat=f['tcp_orientation_xyzw']
    orientation=Rotation.from_quat(quat)
    approach=params['approach']
    source=params['source']
    info=params['current']
    if not _recovery_identity(source,info,f):info=None
    original=np.load(store/source['point_cloud_ref'],allow_pickle=False)
    cloud=np.load(store/info['point_cloud_ref'],allow_pickle=False) if info else original
    cloud=cloud[np.isfinite(cloud).all(1)]
    if not len(cloud):return dict(status='UNKNOWN',ready=False,reason='missing_target_depth')
    with np.load(path/'rgbd.npz',allow_pickle=False) as d:
        tf,k=d['base_from_camera'],d['intrinsics']
        raw=d['depth_m']
        dh,dw=raw.shape
    height,width=xyz.shape[:2]
    def project(points):
        camera=(points-tf[:3,3])@tf[:3,:3]
        rays=camera@k.T
        if np.any(rays[:,2]<=0):raise ValueError('invalid_projection')
        return np.rint(rays[:,:2]/rays[:,2:]*[width/dw,height/dh]).astype('int32'),camera[:,2]
    def arm_hidden(q,cloud):
        uv,z=project(cloud)
        inside=np.all((uv>=0)&(uv<[width,height]),axis=1)
        uv=uv.clip([0,0],[width-1,height-1])
        hidden=np.zeros((height,width),np.uint8)
        for link,pose in arm.poses(q,opening).items():
            if link not in arm.meshes:continue
            vertices=arm.meshes[link][0]@pose[:3,:3].T+pose[:3,3]
            depth=(vertices-tf[:3,3])@tf[:3,2]
            if depth.min()>=z.max() or depth.max()<=0:continue
            if depth.min()<=0:
                # A link straddling the camera plane has no finite image hull.
                # Test the target rays against its silhouette cone instead.
                from scipy.spatial import ConvexHull
                planes=ConvexHull(np.vstack((vertices-tf[:3,3],np.zeros(3)))).equations
                normals=planes[np.isclose(planes[:,3],0.),:3]
                blocked=np.all((cloud-tf[:3,3])@normals.T<=1e-9,axis=1)
                hidden[uv[blocked,1],uv[blocked,0]]=1
                continue
            pixels,_=project(vertices)
            cv2.fillConvexPoly(hidden,cv2.convexHull(pixels),1)
        return ~inside|(hidden[uv[:,1],uv[:,0]]>0)
    def visibility(q):
        return float(1-arm_hidden(q,cloud).mean())
    def evidence_for_reset():
        if not info:return dict(status='UNKNOWN',reason='missing_or_conflicting_instance')
        previous=json.loads((store/source['observation_id']/'metadata.json').read_bytes())
        if previous['episode_id']!=f['episode_id'] or previous['step']!=source['step']:
            return dict(status='UNKNOWN',reason='stale_grasp_source')
        mask=cv2.imread(str(store/info['mask_ref']),0)
        if mask is None or mask.shape!=(height,width):
            return dict(status='UNKNOWN',reason='missing_current_mask')
        mask=cv2.resize(mask,(dw,dh),interpolation=cv2.INTER_NEAREST)>0
        # Same support exclusion as RGB-D occupancy. Only filter registration
        # inputs, never the raw scene, IK, or collision checks.
        def foreground(pts,item,model):
            pts=pts[np.isfinite(pts).all(1)&(pts[:,2]>item['support_z_m']+.004)]
            for link,pose in arm.poses(model.current,model.opening_fraction).items():
                if link not in arm.meshes or not len(pts):continue
                local=(pts-pose[:3,3])@pose[:3,:3]
                pts=pts[arm.meshes[link][2].query(local,distance_upper_bound=.003)[0]>=.003]
            return pts
        prior=WidowXModel(params['urdf'],previous['proprioception'])
        src=foreground(original,source,prior)
        live=foreground(cloud,info,ik)
        return recovery_visibility(src,live,raw,k,tf,mask,lambda pts:arm_hidden(ik.current,pts),
                                   info['yaw_rad']-source['yaw_rad'],params['resolution'],params['visibility'])
    try:
        evidence=evidence_for_reset()
    except (OSError,KeyError,ValueError,np.linalg.LinAlgError,cv2.error) as exc:
        evidence=dict(status='UNKNOWN',reason='observation_unavailable',detail=str(exc))
    depth=False
    if info:
        uv,_=project(cloud)
        # Check depth around the same part of the object, even after a slide.
        contact=np.asarray(params['contact'])
        if evidence['status']=='PASS':
            contact=Rotation.from_quat(evidence['rotation_xyzw']).apply(contact)+evidence['translation_m']
        near=np.linalg.norm(cloud[:,:2]-contact[:2],axis=1)<.03
        depth=bool(near.sum()>=24 and np.all((uv[near]>=0)&(uv[near]<[width,height]))
                   and np.isfinite(xyz[uv[near,1],uv[near,0]]).all())
    def can_open(q):
        return all(arm.arm_clear(q,float(o)) for o in np.linspace(opening,1.,17))
    detached=can_open(ik.current)
    decision=dict(status='UNKNOWN',visibility_evidence=evidence,depth_valid=depth,detached=detached,
                  step=f['step'],pose=start.tolist(),opening=f['gripper_opening'],candidates=[],selected=None)
    if detached and depth and evidence['status']=='PASS':
        return dict(decision,status='PASS',ready=True,elapsed_ms=(perf_counter()-started)*1000)
    decision['ready']=False
    maximum=state['control_cost']['max_step_m']
    backward=-np.asarray(params['direction'])
    directions=[('reverse',backward),('up',np.array([0.,0.,1.])),('left',-tf[:3,0]),('right',tf[:3,0])]
    choices=[(name,start+n*vec) for name,vec in directions for n in params['distances_m']]
    if params['fallback']:choices=[('checked_approach',np.asarray(approach['position_m']))]
    for name,end in choices:
        move=dict(position_m=end.tolist(),orientation_xyzw=quat,speed_scale=1.)
        item=dict(direction=name,pose=move,reason=None)
        decision['candidates'].append(item)
        if not detached and (name not in ('up','reverse') or end[2]<=start[2]):
            item['reason']='contact_risk'
        elif any(np.linalg.norm(end-p)<.005 for p in [start,*params['visited']]):
            item['reason']='already_visited'
        elif np.any(end<state['workspace_min_m']) or np.any(end>state['workspace_max_m']):
            item['reason']='workspace'
        if item['reason']:continue
        distance=np.linalg.norm(end-start)
        samples=max(1,int(np.ceil(distance/.025)))
        q=ik.current.copy()
        for index,pos in enumerate(np.linspace(start,end,samples+1)):
            solution=ik.solve_rotation(pos,orientation.as_matrix(),seed=q)
            free=solution['status']=='FEASIBLE' and bool(arm.arm_clear(solution['joints_rad'],opening))
            check=_sample_record('local_retreat',index,pos,orientation,q,solution,ik.bounds,free)
            if check['reason']:
                item.update(reason=check['reason'],failed_sample=index)
                break
            q=np.asarray(solution['joints_rad'])
        if item['reason']:continue
        if not can_open(q):
            item['reason']='opening_collision'
            continue
        item['predicted_visibility']=visibility(q)
        if item['predicted_visibility']<params['visibility']:
            item['reason']='occluded'
            continue
        angle=(orientation.inv()*Rotation.from_quat(approach['orientation_xyzw'])).magnitude()
        item.update(retreat_samples=interpolation_steps(distance,0.,1.,maximum),
                    return_samples=interpolation_steps(np.linalg.norm(end-approach['position_m']),angle,
                                                       approach['speed_scale'],maximum))
        item['cost']=item['retreat_samples']+item['return_samples']
        item['distance_m']=float(distance)
        if item['retreat_samples']>40:item['reason']='interpolation_limit'
    valid=[v for v in decision['candidates'] if not v['reason']]
    if valid:decision['selected']=min(valid,key=lambda v:(v['cost'],v['distance_m']))
    decision['elapsed_ms']=(perf_counter()-started)*1000
    return decision


def _point_keys(points):
    # Match the stored float32 triplet, never a radius around a loaded point.
    return np.ascontiguousarray(points,dtype='<f4').view('V12').reshape(-1)


def moving_boundary(store,sample,core,points,foreign):
    """Require co-motion in two displaced views AND observed free space at the static site."""
    from scipy.spatial import cKDTree
    from scipy.spatial.transform import Rotation
    from scipy.sparse.csgraph import connected_components
    from rgbd_evidence import native_depth
    empty=np.empty(0,dtype=int)
    tol=sample['error_m']
    band=2*tol
    ids=np.flatnonzero(((points>=core.min(0)-band)&(points<=core.max(0)+band)).all(1))
    distance=cKDTree(core).query(points[ids])[0]
    keep=(distance<=band)&~np.isin(_point_keys(points[ids]),_point_keys(foreign))
    ids,distance=ids[keep],distance[keep]
    if not len(ids):return empty
    pts=points[ids]
    local=Rotation.from_quat(sample['orientation']).inv().apply(pts-sample['position'])
    follows=np.ones(len(ids),bool)
    clear=np.zeros(len(ids),bool)
    displaced=np.zeros(len(ids),bool)
    previous=None
    for j,view in enumerate(sample['motion_views']):
        folder=store/view['artifact']
        try:
            meta=json.loads((folder/'metadata.json').read_bytes())
            if (meta.get('episode_id')!=sample['episode_id'] or meta.get('step')!=view['step']
                    or meta.get('artifact_id')!=view['artifact']):return empty
            xyz,valid,k,tf=native_depth(folder)
        except (OSError,KeyError,ValueError):
            return empty
        # Keep native samples around the measured and predicted locations.
        prior=Rotation.from_quat(view['orientation']).apply(local)+view['position']
        if j<2:
            follows &= np.linalg.norm(prior-pts,axis=1)>4*tol
            if previous is not None:follows &= np.linalg.norm(prior-previous,axis=1)>2*tol
            previous=prior
        sites=np.vstack((pts,prior)) if j<2 else pts
        near=((xyz>=sites.min(0)-band)&(xyz<=sites.max(0)+band)).all(2)
        tree=cKDTree(xyz[valid&near])
        if j<2:
            follows &= tree.query(prior)[0]<=band
            displaced |= tree.query(pts)[0]>tol
        cam=(pts-tf[:3,3])@tf[:3,:3]
        u,v=np.rint((cam@k.T)[:,:2]/np.maximum(cam[:,2:],1e-9)).astype(int).T
        idx=np.flatnonzero((cam[:,2]>0)&(v>=0)&(v<len(valid))&(u>=0)&(u<valid.shape[1]))
        idx=idx[valid[v[idx],u[idx]]]
        observed=xyz[v[idx],u[idx]]
        clear[idx] |= ((observed-pts[idx])@tf[:3,2]>band)&(tree.query(pts[idx])[0]>tol)
    # Only connected extensions of the confirmed surface, never an entire mask.
    hit=np.flatnonzero(follows&clear&displaced)
    if not len(hit):return empty
    tree=cKDTree(pts[hit])
    graph=tree.sparse_distance_matrix(tree,tol,output_type='coo_matrix')
    _,labels=connected_components(graph,directed=False)
    return ids[hit[np.isin(labels,labels[distance[hit]<=tol])]]


def arm_surface_returns(store,sample,points,model,fk):
    """Resolve mixed instance pixels on rigid arm links; never carve a link volume."""
    from ladder_kinematics import WidowXModel
    from rgbd_evidence import native_depth
    from scipy.spatial import cKDTree
    empty=np.empty(0,dtype=int)
    candidates={}
    for link,pose in fk.poses(model.current,model.opening_fraction).items():
        if link not in fk.meshes or 'finger' in link:continue
        local=(points-pose[:3,3])@pose[:3,:3]
        match=fk.meshes[link][2].query(local,distance_upper_bound=.003)[0]<.003
        if match.sum()>=24:candidates[link]=(np.flatnonzero(match),local[match])
    if not candidates:return empty
    tol=sample['error_m']
    votes={k:np.zeros(len(ids),int) for k,(ids,_) in candidates.items()}
    clear={k:np.zeros(len(ids),bool) for k,(ids,_) in candidates.items()}
    vacant={k:0 for k in candidates}
    seen_steps=set()
    seen_frames=set()
    for view in sample['motion_views']:
        if view['step'] in seen_steps or view['artifact'] in seen_frames:continue
        seen_steps.add(view['step'])
        seen_frames.add(view['artifact'])
        folder=store/view['artifact']
        try:
            meta=json.loads((folder/'metadata.json').read_bytes())
            if (meta.get('episode_id')!=sample['episode_id'] or meta.get('step')!=view['step']
                    or meta.get('artifact_id')!=view['artifact']):return empty
            old=WidowXModel(model.urdf,meta['proprioception'])
            if old.opening_fraction is None:return empty
            poses=fk.poses(old.current,old.opening_fraction)
            xyz,valid,k,tf=native_depth(folder)
        except (KeyError,OSError,ValueError,TypeError):return empty
        for link,(ids,local) in candidates.items():
            pose=poses[link]
            prior=local@pose[:3,:3].T+pose[:3,3]
            now=points[ids]
            motion=np.linalg.norm(prior-now,axis=1)
            if motion.max()<=tol:continue
            sites=np.vstack([prior,now])
            use=valid&((xyz>=sites.min(0)-tol)&(xyz<=sites.max(0)+tol)).all(2)
            tree=cKDTree(xyz[use])
            match=(motion>tol)&(tree.query(prior)[0]<=tol)
            votes[link]+=match
            # A missing ray is not proof of free space. Require a measured
            # background behind the current site in a displaced exposure.
            cam=(now-tf[:3,3])@tf[:3,:3]
            u,v=np.rint((cam@k.T)[:,:2]/np.maximum(cam[:,2:],1e-9)).astype(int).T
            ix=np.flatnonzero((motion>4*tol)&(tree.query(now)[0]>tol)&(cam[:,2]>0)
                              &(u>=0)&(u<valid.shape[1])&(v>=0)&(v<len(valid)))
            ix=ix[valid[v[ix],u[ix]]]
            background=(xyz[v[ix],u[ix]]-now[ix])@tf[:3,2]>2*tol
            clear[link][ix]|=match[ix]&background
            if len(ix)==len(ids) and background.all():vacant[link]+=1
    accepted=[]
    for link,(ids,_) in candidates.items():
        hit=ids[(votes[link]>=2)&clear[link]]
        # A long link can leave the camera FOV. Its earlier surface and
        # the clear background at its present site may be in different frames.
        # Only unlock the normal FK filter on an isolated, wholly vacant
        # link surface, never on the hand or its neighbours.
        if (link in ('upper_arm_link','forearm_link') and vacant[link]>=2
                and np.count_nonzero(votes[link])>=24):
            others=np.delete(points,ids,axis=0)
            if not len(others) or np.all(cKDTree(others).query(points[ids])[0]>tol):
                hit=ids[votes[link]>0]
        if len(hit)>=24:accepted.append(hit)
    return np.unique(np.concatenate(accepted)) if accepted else empty


def partition_boundary(store,sample,scene,live,foreign,model):
    from observed_collision import ObservedCollision
    from types import SimpleNamespace
    ids=moving_boundary(store,sample,live,scene.points,foreign)
    pts=scene.points[ids]
    # Let the normal FK self filter handle exact finger hits, retaining every
    # link's collision geometry. All other moving returns enlarge the load.
    fk=ObservedCollision(model.urdf,model,SimpleNamespace(points=pts,exact_obstacles=True),scene.held_points)
    fingers=np.zeros(len(ids),bool)
    for name,pose in fk.poses(model.current,model.opening_fraction).items():
        if 'finger' in name and name in fk.meshes:
            local=(pts-pose[:3,3])@pose[:3,:3]
            fingers |= fk.meshes[name][2].query(local)[0]<.003
    arm=arm_surface_returns(store,sample,scene.protected,model,fk)
    scene.robot_returns=np.vstack([scene.protected[arm],pts[fingers]])
    scene.protected=np.delete(scene.protected,arm,axis=0)
    scene.points=np.delete(scene.points,ids[~fingers],axis=0)
    scene.protected=scene.protected[~np.isin(_point_keys(scene.protected),_point_keys(pts))]
    scene.boundary_stats=dict(arm=len(arm),finger=int(fingers.sum()),payload=int((~fingers).sum()))
    return np.vstack([live,pts[~fingers]])


def payload_scene(store,frame,xyz,stamp,sample,grip,*,plate=False,model=None):
    """Partition exact observations before voxelization. Never carve a box or a radius."""
    from scipy.spatial import cKDTree
    from scipy.spatial.transform import Rotation
    if (not sample or (sample.get('projection_only') and not plate)
            or sample['episode_id']!=stamp['episode_id'] or sample['step']!=stamp['step']
            or sample['artifact']!=frame or sample['grip_operation_id']!=grip):
        raise ValueError('payload_binding_mismatch')

    def selected(view):
        chunks=[]
        for m in view['members']:
            obj,info=detection(store,view['artifact'],m['instance_id'])
            if (info['observation_id']!=view['artifact'] or info['step']!=view['step']
                    or info['object_id']!=m['object_id'] or len(obj.points_m)!=m['total']):
                raise ValueError('payload_source_mismatch')
            valid=np.unpackbits(np.frombuffer(bytes.fromhex(m['selection']),dtype='u1'))[:m['total']].astype(bool)
            if len(valid)!=m['total'] or valid.sum()!=m['count']:raise ValueError('payload_selection_mismatch')
            chunks.append(obj.points_m[valid])
        return np.vstack(chunks)

    live=selected(sample)
    folder=store/frame
    # Sharing a measured return with any other instance vetoes subtraction.
    member_ids={m['instance_id'] for m in sample['members']}
    protected=np.zeros(xyz.shape[:2],dtype=bool)
    for path in folder.glob('instance-*/mask.png'):
        if path.parent.name[9:] in member_ids:continue
        mask=cv2.imread(str(path),0)
        if mask is None or mask.shape!=protected.shape:raise ValueError('invalid_scene_mask')
        protected|=mask>0
    foreign=xyz[protected&np.isfinite(xyz).all(2)]
    live=live[~np.isin(_point_keys(live),_point_keys(foreign))]
    scene=Scene(xyz)
    matched=np.isin(_point_keys(scene.points),_point_keys(live))
    live=scene.points[matched]
    if len(live)<24:raise ValueError('no_confirmed_payload_surface')
    scene.points=scene.points[~matched]
    scene.protected=protected_points(folder,xyz)
    scene.protected=scene.protected[~np.isin(_point_keys(scene.protected),_point_keys(live))]
    scene.held_points=np.empty((0,3))  # Already partitioned. Do not remove neighbours within 3 mm.
    scene.exact_obstacles=True
    if (model is not None and model.opening_fraction is not None and len(sample.get('motion_views',()))==3):
        live=partition_boundary(store,sample,scene,live,foreign,model)
    scene.claimed=live
    rot=Rotation.from_quat(sample['orientation'])
    local=rot.inv().apply(live-sample['position'])
    measured=cKDTree(local)
    fused=[local]
    for old in sample.get('history',[]):
        if (old['step']!=sample['step']-1 or any(old[k]!=sample[k] for k in
                ('episode_id','owner_acb','subject','grip_operation_id','session_id'))):
            raise ValueError('payload_history_mismatch')
        prior=Rotation.from_quat(old['orientation']).inv().apply(selected(old)-old['position'])
        distance=measured.query(prior)[0]
        # Reconfirm in the current wrist frame. A slide/rotation invalidates old registration.
        if np.median(distance)<=sample['error_m'] and np.median(cKDTree(prior).query(local)[0])<=sample['error_m']:
            fused.append(prior[distance<=sample['error_m']])
    if sample.get('source_registered'):
        source=sample['source']
        original=pickup_body(*detection(store,source['artifact'],source['instance']))
        pickup=Rotation.from_quat(source['orientation']).inv().apply(original.points_m-source['position'])
        if plate:
            scene.pickup_residual=float(np.median(measured.query(pickup)[0]))
            scene.recent_count=sum(map(len,fused))
        fused.append(pickup)
    body=rot.apply(np.vstack(fused))+sample['position']
    center,extent,yaw=fit_box(body,float(body[:,2].min()))
    # Collision bounds in refine_paths use all measured extrema, never percentile-clipped points.
    target=Detection('payload',center,extent,yaw,float(body[:,2].max()),body)
    scene.payload_stats=dict(step=sample['step'],grip=grip,live=len(live),historical=len(body)-len(live),
                             extent_m=np.ptp(body,axis=0).tolist(),external=len(scene.points))
    if hasattr(scene,"boundary_stats"):scene.payload_stats["motion_boundary"]=scene.boundary_stats
    return target,scene


def repeated_grip_returns(extra,live,previous,original,tcp,support,resolution):
    """New labels can repeat the same depth samples during a lift. No ID merge."""
    from scipy.spatial import cKDTree
    same=np.isin(_point_keys(extra),_point_keys(live))
    if same.sum()<24:return np.zeros(len(extra),bool)
    # Preserve low/static returns, independent neighbours and partial new surfaces.
    same &= extra[:,2]>support+resolution
    # Original occupancy can include the grasped object itself. Require
    # the repeated surface to connect to the raised segment at the fingers.
    from scipy.sparse.csgraph import connected_components
    same &= cKDTree(previous).query(extra)[0]<=resolution
    indices=np.flatnonzero(same)
    if not len(indices):return same
    tree=cKDTree(extra[indices])
    _,labels=connected_components(tree.sparse_distance_matrix(tree,resolution,output_type='coo_matrix'),directed=False)
    near=np.linalg.norm(extra[indices]-tcp,axis=1)<=2*resolution
    same[indices]=np.isin(labels,labels[near])
    if (same.sum()<24
            or np.median(extra[same,2])<=np.median(original[:,2])+2*resolution):
        same[:]=False
    return same


def carried_returns(pts,views,original,tcp,rot,resolution,*,check_close=False,source_at_close=None):
    """Match individual measured surfaces, not semantic track numbers."""
    from scipy.spatial import cKDTree
    keep=np.zeros(len(pts),bool)
    if len(pts)<24 or len(views)<2:return keep
    if check_close and source_at_close is None:
        cloud,contact,_=views[0]
        if (np.median(cKDTree(original).query(cloud)[0])>resolution
                or np.min(np.linalg.norm(cloud-contact,axis=1))>.074/2+resolution):
            return keep
    body=rot.inv().apply(pts-tcp)
    # Require both grip-frame agreement and separation from a stationary
    # surface in the base frame. Preserve all unmatched background returns.
    matched=pts[:,2]>np.max(original[:,2])+resolution
    if source_at_close is not None:
        # An unverified lift must also register to the actual pickup surface
        # at the measured close pose. Keep unregistered points external.
        pos,orientation=source_at_close
        source=orientation.inv().apply(original-pos)
        if np.min(np.linalg.norm(source,axis=1))>.074/2+resolution:return keep
        dist=cKDTree(source).query(body)[0]
        if np.median(dist)>resolution:return keep
        matched &= dist<=2*resolution
    matches=np.zeros(len(pts),int)
    displaced=np.zeros(len(pts),bool)
    for cloud,pos,orientation in views:
        if len(cloud)<24:return keep
        dist=cKDTree(orientation.inv().apply(cloud-pos)).query(body)[0]
        if np.median(dist)>resolution:return keep
        matches+=dist<=2*resolution
        if np.linalg.norm(tcp-pos)>=4*resolution:
            # Occupancy of two vertical cross sections can overlap even
            # for a translating object. Compare each point in both frames.
            displaced |= (dist<=2*resolution) & (dist<cKDTree(cloud).query(pts)[0])
    matched &= displaced & (matches>=2)
    if matched.sum()<24:return keep
    return matched


def overlapping_returns(pts,observed,samples,original,tcp,rot,resolution,opening):
    # Only a co-moving, connected surface at the jaws can duplicate the
    # bound live observation. Leave nearby or conflicting components external.
    from scipy.spatial import cKDTree
    from scipy.sparse.csgraph import connected_components
    same=np.isin(_point_keys(pts),_point_keys(observed))
    if same.sum()<24:return np.zeros(len(pts),bool)
    keep=carried_returns(pts,samples,original,tcp,rot,resolution)
    idx=np.flatnonzero(keep)
    if not len(idx):return keep
    tree=cKDTree(pts[idx])
    _,labels=connected_components(tree.sparse_distance_matrix(tree,resolution,output_type='coo_matrix'),directed=False)
    near=np.linalg.norm(pts[idx]-tcp,axis=1)<=.074*opening/2+2*resolution
    shared=np.bincount(labels[same[idx]],minlength=len(idx))
    keep[idx]=(shared[labels]>=24)&np.isin(labels,labels[near])
    if keep.any():
        # Static and moving depth rays can coincide on a tilted surface.
        # Only extend to identical live source pixels contiguous with the
        # confirmed surface and matching both measured poses.
        fringe=same & (pts[:,2]>np.max(original[:,2])+resolution)
        fringe &= cKDTree(pts[keep]).query(pts)[0]<=resolution
        body=rot.inv().apply(pts-tcp)
        for cloud,pos,orientation in samples:
            fringe &= cKDTree(orientation.inv().apply(cloud-pos)).query(body)[0]<=2*resolution
        keep |= fringe
    return keep


def retreat_protection(folder,xyz,model):
    # Preserve the entire measured object, not just its fitted cloud. A
    # disconnected mask island with no measured instance samples can wrongly
    # suppress the native FK self-filter. Only restore it on a complete FK hit.
    primary=[]
    islands={}
    for mask in folder.glob('instance-*/mask.png'):
        image=cv2.imread(str(mask),0)
        if image is None or image.shape!=xyz.shape[:2]:raise ValueError('invalid_scene_mask')
        valid=(image>0)&np.isfinite(xyz).all(2)
        pts=xyz[valid]
        if not len(pts):continue
        # Pixels on the finger silhouette can be connected in image space
        # to a much lower tabletop object. Split only at depth discontinuities.
        from scipy.sparse import coo_matrix
        from scipy.sparse.csgraph import connected_components
        ids=np.full(valid.shape,-1,int)
        ids[valid]=np.arange(len(pts))
        a=np.r_[ids[:-1,:].ravel(),ids[:,:-1].ravel()]
        b=np.r_[ids[1:,:].ravel(),ids[:,1:].ravel()]
        pair=(a>=0)&(b>=0)
        a,b=a[pair],b[pair]
        close=np.linalg.norm(pts[a]-pts[b],axis=1)<.005
        graph=coo_matrix((np.ones(close.sum()),(a[close],b[close])),shape=(len(pts),len(pts)))
        _,parts=connected_components(graph,directed=False)
        measured=np.load(mask.parent/'points.npy',allow_pickle=False)
        bound=np.isin(_point_keys(pts),_point_keys(measured))
        if not bound.any():
            primary.append(pts)
            continue
        keep=np.isin(parts,parts[bound])
        primary.append(pts[keep])
        for n in np.unique(parts[~keep]):
            islands[f'{mask.parent.name}:{n}']=pts[parts==n]
    external,links=external_instances(islands,model,mask_fragments=True)
    return np.vstack([np.empty((0,3)),*primary,*external.values()]),links


def external_instances(groups,model,*,mask_fragments=False):
    """Don't protect a false semantic label against the existing FK self filter.

    Require every return to be on the same link at capture. For unloaded
    retreat only, allow unbound mask fragments on the open finger surface
    within the existing 1 mm visual tolerance. Never subtract a held item.
    """
    from observed_collision import ObservedCollision
    from types import SimpleNamespace
    if not groups or model.opening_fraction is None:return groups,[]
    empty=np.empty((0,3))
    fk=ObservedCollision(model.urdf,model,SimpleNamespace(points=empty),empty)
    poses=fk.poses(model.current,model.opening_fraction)
    external={}
    matches=[]
    for key,points in groups.items():
        names=('upper_arm_link','forearm_link')
        if mask_fragments:names+=('left_finger_link','right_finger_link')
        for link in names:
            if link not in fk.meshes or (len(points)<24 and not mask_fragments):continue
            pose=poses[link]
            vertices,_,surface=fk.meshes[link]
            local=(points-pose[:3,3])@pose[:3,:3]
            if np.any(local.min(0)<vertices.min(0)-.003) or np.any(local.max(0)>vertices.max(0)+.003):continue
            distance=surface.query(local,distance_upper_bound=.003)[0]
            if np.all(distance<(.001 if 'finger' in link else .003)):
                matches.append(dict(instance=key,link=link,points=len(points),max_distance_m=float(distance.max())))
                break
        else:external[key]=points
    return external,matches


def wrist_returns(groups,model,live,previous,prior_pose,earlier,early_pose,tcp,rot,tol,*,depth_views=None):
    # Only for an already registered payload. A mask spanning multiple
    # actual robot links is not an independent obstacle. Keep the original
    # depth points for the native FK filter and protect unmatched returns.
    from observed_collision import ObservedCollision
    from types import SimpleNamespace
    from scipy.spatial import cKDTree
    empty=np.empty((0,3))
    if not groups or model.opening_fraction is None:return empty,[],[]
    fk=ObservedCollision(model.urdf,model,SimpleNamespace(points=empty),empty)
    poses=fk.poses(model.current,model.opening_fraction)
    matched=[]
    added=[]
    links=[]
    for key,pts in groups.items():
        if len(pts)<24 or np.max(pts[:,2])<tcp[2]:continue
        own=np.zeros(len(pts),bool)
        support=[]
        fingers={}
        for name in ('wrist_link','gripper_link','gripper_bar_link','left_finger_link','right_finger_link'):
            if name not in fk.meshes or name not in poses:continue
            pose=poses[name]
            local=(pts-pose[:3,3])@pose[:3,:3]
            hit=fk.meshes[name][2].query(local,distance_upper_bound=.003)[0]<.003
            if hit.sum()>=24:support.append(name)
            if 'finger' in name and hit.any():fingers[name]=hit
            own |= hit
        if not any(n in support for n in ('wrist_link','gripper_link','gripper_bar_link')) or len(support)<2:
            # An occluded tabletop mask can pick up isolated finger pixels.
            # Keep them in the scene. Restore the native FK self filter only
            # for a disconnected island observed moving with that finger.
            if not depth_views or np.linalg.norm(tcp-early_pose[0])<4*tol:continue
            for name,hit in fingers.items():
                if (~hit).sum()<24:continue
                island=pts[hit]
                if np.min(cKDTree(pts[~hit]).query(island)[0])<=2*tol:continue
                before,lift=depth_views()
                if before is None or lift is None:continue
                prior=early_pose[1].apply(rot.inv().apply(island-tcp))+early_pose[0]
                if (np.max(lift.query(prior)[0])>.003 or
                        np.min(before.query(island)[0])<=2*tol):continue
                matched.append(island)
                links.append(dict(instance=key,links=[name],points=len(island),basis='displaced_finger_depth'))
            continue
        links.append(dict(instance=key,links=support,points=int(own.sum())))
        matched.append(pts[own])
        extra=pts[~own]
        if not len(extra):continue
        local=rot.inv().apply(extra-tcp)
        follows=cKDTree(live).query(extra)[0]<tol
        for cloud,(pos,orientation) in ((previous,prior_pose),(earlier,early_pose)):
            follows &= cKDTree(cloud).query(orientation.apply(local)+pos)[0]<2*tol
        follows &= cKDTree(earlier).query(extra)[0]>2*tol
        if follows.any():added.append(extra[follows])
    return np.vstack([empty,*matched]),added,links


def lifted_surface(store,params,load,groups,original,tcp,rot):
    # A single moving surface may be split across unrelated semantic masks.
    # Compare raw depth, not labels. Never claim table or stationary returns.
    from scipy.spatial import cKDTree
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial.transform import Rotation
    ref=params.get('lift_depth')
    if not ref or not groups or len(ref['views'])!=2:return {}
    tol=ref['resolution']
    src=Rotation.from_quat(ref['orientation']).inv().apply(original-ref['position'])
    pts=np.vstack(list(groups.values()))
    body=rot.inv().apply(pts-tcp)
    dist=cKDTree(src).query(body)[0]
    idx=np.flatnonzero((pts[:,2]>original[:,2].max()+tol)&(dist<=max(np.ptp(src,axis=0))))
    if len(idx)<24 or (dist[idx]<=tol).sum()<24:return {}
    moving=np.ones(len(idx),bool)
    # Use pre-contact depth as an independent static-scene veto. During
    # lift the wrist itself can occupy the same base-frame coordinates.
    source=store/params['object_frame']
    stamp=json.loads((source/'metadata.json').read_bytes())
    if stamp['episode_id']!=params['episode'] or not stamp['step']<ref['close_step']:return {}
    _,initial=load(source)
    if initial is None:return {}
    scene=initial[np.isfinite(initial).all(2)]
    if not len(scene):return {}
    moving &= cKDTree(scene).query(pts[idx])[0]>2*tol
    previous=params['step']
    for v in ref['views']:
        folder=store/v['frame']
        stamp=json.loads((folder/'metadata.json').read_bytes())
        if stamp['step']!=v['step'] or stamp['episode_id']!=params['episode'] or not ref['close_step']<v['step']<previous:
            raise ValueError('stale_grip_sample')
        _,depth=load(folder)
        if depth is None:return {}
        tree=cKDTree(depth[np.isfinite(depth).all(2)])
        prior=Rotation.from_quat(v['orientation']).apply(body[idx])+v['position']
        moving &= (tree.query(prior)[0]<=2*tol)&(np.linalg.norm(pts[idx]-prior,axis=1)>=4*tol)
        previous=v['step']
    idx=idx[moving]
    if len(idx)<24:return {}
    unique,inverse=np.unique(pts[idx],axis=0,return_inverse=True)
    tree=cKDTree(unique)
    # Bound dense-neighbour memory. Unsupported geometry stays external.
    if tree.count_neighbors(tree,2*tol)>4000000:return {}
    graph=tree.sparse_distance_matrix(tree,2*tol,output_type='coo_matrix')
    _,labels=connected_components(graph,directed=False)
    labels=labels[inverse.reshape(-1)]
    own=np.zeros(len(pts),bool)
    for n in np.unique(labels):
        ids=idx[labels==n]
        if (len(np.unique(inverse.reshape(-1)[labels==n]))<24 or
                np.min(np.linalg.norm(body[ids],axis=1))>.074*ref['opening']/2+2*tol):continue
        core=ids[dist[ids]<=2*tol]
        if len(core) and np.max(cKDTree(pts[core]).query(pts[ids])[0])<=2*tol:
            own[ids]=True
    if np.count_nonzero(own & (dist<=tol))<24:return {}
    return dict(zip(groups,np.split(own,np.cumsum(list(map(len,groups.values())))[:-1])))


def mixed_arm_mask(groups,model):
    # Require a measured multi-link image of the robot. Let the ordinary
    # self filter handle only exact FK hits, never a whole object mask.
    from types import SimpleNamespace
    from observed_collision import ObservedCollision,robot_meshes
    empty=np.empty((0,3))
    if not groups or model.opening_fraction is None:return groups,[]
    fk=ObservedCollision(model.urdf,model,SimpleNamespace(points=empty),empty)
    poses=fk.poses(model.current,model.opening_fraction)
    surfaces={name:(mesh[2],.003) for name,mesh in fk.meshes.items()}
    surfaces.update({name:(tree,.001) for name,tree in robot_meshes(model.urdf,visual_only=True)[1].items()})
    clean={}
    records=[]
    for key,pts in groups.items():
        hits={}
        matched=np.zeros(len(pts),bool)
        for name,(tree,tol) in surfaces.items():
            if name not in poses:continue
            pose=poses[name]
            local=(pts-pose[:3,3])@pose[:3,:3]
            hit=tree.query(local,distance_upper_bound=tol)[0]<tol
            if hit.sum()>=24:hits[name]=int(hit.sum())
            matched |= hit
        if len(hits)>1 and 'wrist_link' in hits and 'gripper_link' in hits:
            records.append(dict(instance=key,links=hits,points=int(matched.sum())))
            clean[key]=pts[~matched]
        else:clean[key]=pts
    return clean,records


def check_selected_scene(store,params,load):
    """Revalidate a selected suffix, using this exposure's depth and measured joints."""
    from ladder_kinematics import WidowXModel
    from transfer_routes import refine_paths
    from scipy.spatial.transform import Rotation
    from collections import Counter
    folder=store/params['before']
    stamp=json.loads((folder/'metadata.json').read_bytes())
    if stamp['episode_id']!=params['episode'] or stamp['step']!=params['step']:
        raise ValueError('stale_scene')
    state=stamp['proprioception']
    model=WidowXModel(params['urdf'],state)
    flange=np.asarray(state['flange_pose_base'])
    start=flange[:3,3]+flange[:3,:3]@model.tip_offset
    rot=Rotation.from_matrix(flange[:3,:3])
    if params['stage']=='contact':
        from control_cost import interpolation_fits
        end=params['route']['contact']
        if not interpolation_fits(start,end['position_m'],rot.as_quat(),end['orientation_xyzw'],
                                  end['speed_scale'],state['control_cost']):
            return dict(status='UNKNOWN',scene=folder.name,reason='interpolation_limit')
    _,xyz=load(folder)
    if xyz is None:raise ValueError('missing_scene_depth')
    current=pickup_body(*detection(store,params.get('object_frame',folder.name),params['instance']))
    route=dict(params['route'],candidate_index=0)
    dst,_=detection(store,params['destination_frame'],params['destination'])
    rejected=Counter()
    from observed_collision import ObservedCollision
    groups={k:detection(store,folder.name,k)[0].points_m for k in params.get('changed_instances',[])}
    changes,links=external_instances(groups,model)
    sample=params.get('payload')
    prepared=lifted=None
    if sample and params.get('lift_depth') and not sample.get('source_registered'):
        # A merged wrist + load mask can easily pass co-motion. If the
        # source mask itself contains the arm, re-partition its actual pixels
        # together with all changed masks. Without a confirmed moving surface
        # keep the original conservative collision outcome.
        prepared=payload_scene(store,folder.name,xyz,stamp,sample,params['grip_operation_id'],model=model)
        combined=dict(changes)
        for member in sample['members']:
            key=member['instance_id']
            combined[key]=detection(store,folder.name,key)[0].points_m
        filtered,hits=mixed_arm_mask(combined,model)
        if any(h['instance']==sample['members'][0]['instance_id'] for h in hits):
            lift=lifted_surface(store,params,load,filtered,current.points_m,start,rot)
            if lift and lift[sample['members'][0]['instance_id']].sum()>=24:
                lifted=lift
                params=dict(params,payload=None)
                changes=filtered
                links.extend(hits)
    if params.get('unloaded_plate_retreat'):
        if params['stage']!='retreat':raise ValueError('invalid_unloaded_stage')
        end=np.asarray(route['retreat']['position_m'])
        if np.any(end<state['workspace_min_m']) or np.any(end>state['workspace_max_m']):
            raise ValueError('outside_workspace')
        scene=Scene(xyz)
        scene.exact_obstacles=True
        # No subtraction after open. Even the released item is external.
        protected,links=retreat_protection(folder,xyz,model)
        obstacle=ObservedCollision(model.urdf,model,scene,np.empty((0,3)),protected=protected)
    elif params.get('payload'):
        current,scene=prepared or payload_scene(store,folder.name,xyz,stamp,params['payload'],params['grip_operation_id'],model=model)
        # Both fixed and replanned suffixes are based at the measured TCP.
        route['resume_from']=dict(position_m=start.tolist(),orientation_xyzw=rot.as_quat().tolist())
        if params.get('changed_instances'):
            # This is the supplemental change-set check on an already fully checked
            # route. Keep all ambiguous returns, including neighbours in the same voxel.
            changed=np.vstack(list(changes.values())) if changes else np.empty((0,3))
            scene.points=changed[~np.isin(_point_keys(changed),_point_keys(scene.claimed))]
            scene.protected=scene.points
            if hasattr(scene,'robot_returns'):
                scene.protected=scene.points[~np.isin(_point_keys(scene.points),_point_keys(scene.robot_returns))]
            ref=params.get('live_source')
            if ref and ref.get('displaced') and params['payload'].get('source_registered'):
                live,meta=detection(store,folder.name,ref['instance_id'])
                prev=ref['previous']
                prior,old=detection(store,prev['observation_id'],prev['instance_id'])
                anchor=ref['displaced']
                earlier,past=detection(store,anchor['frame'],anchor['instance'])
                if (not all(m['object_id']==ref['object_id'] for m in (meta,old,past))
                        or meta['step']!=params['step'] or old['step']!=params['step']-1
                        or past['step']!=anchor['step'] or past['step']>=old['step']):
                    raise ValueError('stale_grip_sample')
                def pose(v):return np.array(v['position']),Rotation.from_quat(v['orientation'])
                from functools import lru_cache
                @lru_cache(maxsize=1)
                def depth_views():
                    from scipy.spatial import cKDTree
                    def tree(frame):
                        _,depth=load(store/frame)
                        if depth is None:return None
                        pts=depth[np.isfinite(depth).all(2)]
                        return cKDTree(pts) if len(pts)>=200 else None
                    return tree(params['object_frame']),tree(anchor['frame'])
                wrist,added,hits=wrist_returns({k:v for k,v in changes.items() if k in ref['moving']},
                    model,live.points_m,prior.points_m,pose(ref),earlier.points_m,pose(anchor),start,rot,ref['resolution'],
                    depth_views=depth_views)
                if hits:
                    links.extend(hits)
                    if added:
                        body=np.vstack([current.points_m,*added])
                        center,extent,yaw=fit_box(body,float(body[:,2].min()))
                        current=Detection(current.name,center,extent,yaw,float(body[:,2].max()),body)
                        scene.points=scene.points[~np.isin(_point_keys(scene.points),_point_keys(np.vstack(added)))]
                        scene.payload_stats.update(bound_edge_points=sum(map(len,added)))
                    scene.protected=scene.points[~np.isin(_point_keys(scene.points),_point_keys(wrist))]
            scene.payload_stats.update(changed_external=len(scene.points))
        obstacle=ObservedCollision(model.urdf,model,scene,scene.held_points,protected=scene.protected)
    elif params.get('changed_instances'):
        # Supplemental drift check. A second label does not create new depth.
        live=params.get('live_source')
        external=[]
        duplicate=[]
        matched=[]
        if lifted is None:lifted=lifted_surface(store,params,load,changes,current.points_m,start,rot)
        for key,pts in changes.items():
            if key in lifted and lifted[key].any():
                duplicate.append(pts[lifted[key]])
                matched.append(key)
                pts=pts[~lifted[key]]
                if not len(pts):continue
            reference=params.get('close_views',{}).get(key)
            views=reference or params.get('carry_views')
            if views and detection(store,folder.name,key)[0].name==current.name:
                samples=[]
                for v in views:
                    anchor,meta=detection(store,v['frame'],v['instance'])
                    if (meta['object_id']!=v['source'] or meta['step']!=v['step']
                            or anchor.name!=current.name or meta['step']>=params['step']):
                        raise ValueError('stale_grip_sample')
                    samples.append((anchor.points_m,np.array(v['position']),Rotation.from_quat(v['orientation'])))
                close=params.get('source_at_close')
                origin=(np.asarray(close['position']),Rotation.from_quat(close['orientation'])) if close else None
                shared=carried_returns(pts,samples,current.points_m,start,rot,params['resolution'],
                                       check_close=bool(reference),source_at_close=origin)
                if shared.any():
                    matched.append(key)
                    duplicate.append(pts[shared])
                    pts=pts[~shared]
            if live and len(pts) and key in live.get('moving',live['new']):
                observed,meta=detection(store,folder.name,live['instance_id'])
                prev=live['previous']
                prior,old=detection(store,prev['observation_id'],prev['instance_id'])
                if (meta['object_id']!=live['object_id'] or old['object_id']!=live['object_id']
                        or meta['step']!=params['step'] or old['step']!=params['step']-1):
                    raise ValueError('stale_grip_sample')
                shared=np.zeros(len(pts),bool)
                ref=live.get('displaced')
                if ref:
                    anchor,info=detection(store,ref['frame'],ref['instance'])
                    if info['object_id']!=meta['object_id'] or info['step']!=ref['step'] or info['step']>=old['step']:
                        raise ValueError('stale_grip_sample')
                    samples=[(a.points_m,np.asarray(v['position']),Rotation.from_quat(v['orientation']))
                             for a,v in ((anchor,ref),(prior,live))]
                    shared=overlapping_returns(pts,observed.points_m,samples,current.points_m,
                                               start,rot,live['resolution'],live['opening'])
                    if shared.any():matched.append(key)
                if key in live['new']:
                    shared |= repeated_grip_returns(pts,observed.points_m,prior.points_m,current.points_m,
                                              start,meta['support_z_m'],live['resolution'])
                if shared.any():
                    duplicate.append(pts[shared])
                    pts=pts[~shared]
            external.append(pts)
        moved=np.vstack(external) if external else np.empty((0,3))
        if duplicate:
            # Check both the original load and the actual lifted returns. Keep
            # every distinct external point, even in a shared downsample voxel.
            actual=np.vstack(duplicate)
            scene=Scene(xyz)
            scene.points=moved
            scene.payload_stats=dict(duplicate_returns=len(actual),external=len(moved),carried_instances=matched)
            contact=route['contact']
            wrist=Rotation.from_quat(contact['orientation_xyzw'])
            initial=rot.apply(wrist.inv().apply(current.points_m-contact['position_m']))+start
            body=np.vstack([initial,actual])
            center,extent,yaw=fit_box(body,float(body[:,2].min()))
            current=Detection(current.name,center,extent,yaw,float(body[:,2].max()),body)
            route['resume_from']=dict(position_m=start.tolist(),orientation_xyzw=rot.as_quat().tolist())
        else:
            scene=Scene(xyz)
            scene.points=moved
        obstacle=ObservedCollision(model.urdf,model,scene,np.empty((0,3)),protected=moved)
    else:
        scene=Scene(xyz)
        obstacle=ObservedCollision(model.urdf,model,scene,current.points_m,protected=protected_points(folder,xyz))
    obstacles=[obstacle]
    if getattr(scene,'payload_stats',{}).get('duplicate_returns'):
        original_frame=store/params['object_frame']
        before=json.loads((original_frame/'metadata.json').read_bytes())
        prev=WidowXModel(params['urdf'],before['proprioception'])
        _,data=load(original_frame)
        initial_scene=Scene(data)
        initial_obstacle=ObservedCollision(prev.urdf,prev,initial_scene,
                   pickup_body(*detection(store,params['object_frame'],params['instance'])).points_m,
                   protected=protected_points(original_frame,data,exclude=params['instance']))
        obstacles.append(initial_obstacle)
    def checked(path,stage):
        for obs in obstacles:
            trace={}
            obs.blocker_audit={}
            if not refine_paths([dict(path)],[{}],current,scene,model,stamp,state['control_cost'],
                    start,rot,None,dst,rejections=rejected,obstacle=obs,fixed_from=stage,
                    motion_audit={None:trace}):
                failures=trace.get('route_rejections',[])
                if len(failures)==1 and failures[0]['reason']=='arm_collision' and obs.blocker_audit:
                    failure=failures[0]
                    blocker.update(obs.blocker_audit,stage=failure['stage'],
                                   sample_index=failure['sample_index'])
                return False
        return True
    blocker={}
    ok=checked(route,params['stage'])
    result=dict(status='PASS' if ok else 'UNKNOWN',scene=folder.name,
                payload=getattr(scene,'payload_stats',None),
                reason='checked_current_scene' if ok else next(iter(rejected),'path_not_feasible'))
    if blocker:result['blocker']=dict(blocker)
    if links:result['robot_surfaces']=links
    if (not ok and (len(obstacles)==2 or params.get('payload')) and params.get('allow_carry_revision')
            and params['stage'] in ('clearance','transit') and route.get('plate_destination')
            and not route.get('plate_action')):
        if params.get('payload'):
            # The old path was checked against a delta. A different route
            # needs the complete current scene, not just changed instances.
            _,full=payload_scene(store,folder.name,xyz,stamp,params['payload'],params['grip_operation_id'],model=model)
            obstacles.append(ObservedCollision(model.urdf,model,full,full.held_points,protected=full.protected))
        # Never dispatch the rejected command. Check a bounded replacement
        # from the measured pose against both the pickup and the live change set.
        from control_cost import interpolation_fits
        target=np.array(route['transit']['position_m'])
        quat=rot.as_quat()
        end=route['transit']['orientation_xyzw']
        cost=state['control_cost']
        result['alternatives']=[]
        for rise in (.02,.04,.06):
            via=start.copy()
            via[2]=max(start[2],target[2])+rise
            dest=target.copy()
            dest[2]=via[2]
            if (np.any(np.minimum(via,dest)<state['workspace_min_m']) or
                    np.any(np.maximum(via,dest)>state['workspace_max_m'])):continue
            speed=route['transit']['speed_scale']
            if not (interpolation_fits(start,via,quat,quat,speed,cost)
                    and interpolation_fits(via,dest,quat,end,speed,cost)):continue
            candidate=dict(route,clearance=dict(position_m=via.tolist(),orientation_xyzw=quat.tolist(),speed_scale=speed),
                           transit=dict(route['transit'],position_m=dest.tolist()))
            rejected.clear()
            safe=checked(candidate,'clearance')
            result['alternatives'].append(dict(rise=rise,reason=next(iter(rejected),'clear')))
            if safe:
                result['replacement']={k:candidate[k] for k in ('resume_from','clearance','transit')}
                break
    return result


def settled_on_plate(receipt,info,gap,overlap,contact):
    # A curved object can hide its underside. Require actual near-floor returns
    # and the same stationary body in two exposures spanning gripper withdrawal.
    prior=receipt.get('at_open')
    if (not prior or overlap<=.9 or gap is None or gap<=.006 or contact.get('near_floor',0)<24
            or prior['object_id']!=info.get('object_id') or prior['step']!=receipt['step']
            or prior['step']>=info['step'] or prior['observation_id']==info['observation_id']):
        return False
    return all(np.linalg.norm(np.asarray(info[key])-prior[key])<=.005
               for key in ('center_m','extent_m'))


def plate_outcome(source,plate,tip,receipt,gap,*,observed_support=False,settled=False):
    from transfer_planning import plate_projection
    check,_,_=plate_projection(plate,source,receipt['threshold'],resting=gap is not None,correction=False)
    normal=np.array(check['normal'])
    rise=float((tip-receipt['origin']['position_m'])@normal)
    # The open gripper has retreated, while the observed underside remains
    # on the support, not raised by the same displacement as the gripper.
    separated=bool(receipt['open_confirmed'] and rise>.005 and gap is not None
                   and ((abs(gap)<=.006 and rise-gap>.005) or (settled and rise>.010)))
    # The resting object can hide its own footprint from the floor raster.
    # Keep the existing support fit and separation check independent of release admission.
    supported=check['area_ok'] or observed_support or settled
    status='FAIL' if not supported else 'PASS' if separated else 'UNKNOWN'
    return dict(status=status,plate_separated=separated,footprint_overlap=check['overlap'],
                reason='plate_'+('outside' if not supported else
                                 'stationary_contact_after_retreat' if separated and settled else
                                 'supported_after_retreat' if separated else 'separation_uncertain'))


def registered_plate_check(store,params,dst,load):
    """Test the grip-bound shape against current depth before projecting it.
    Never substitute these projected points for a SWS observation or a path.
    """
    from scipy.spatial.transform import Rotation
    from scipy.spatial import cKDTree
    from transfer_planning import plate_projection,plate_reference
    held=params['_held']
    ref=held['registered_grip']
    source,info=detection(store,ref['frame'],ref['instance'])
    if info['object_id']!=ref['producer'] or info['observation_id']!=ref['frame']:
        raise ValueError('grip_source_mismatch')
    local=Rotation.from_quat(ref['contact_orientation']).inv().apply(pickup_body(source,info).points_m-ref['contact'])
    points=Rotation.from_quat(ref['orientation']).apply(local)+ref['position']
    _,depth=load(store/params['before'])
    if depth is None:return dict(status='UNKNOWN',reason='missing_scene_depth')
    actual=depth[np.isfinite(depth).all(2)]
    if ref.get('suspect_instance'):
        from types import SimpleNamespace
        from observed_collision import ObservedCollision
        from ladder_kinematics import WidowXModel
        _,suspect=detection(store,params['before'],ref['suspect_instance'])
        tol=ref['resolution']
        if (suspect['observation_id']!=params['before'] or suspect['object_id']!=info['object_id']
                or max(suspect['extent_m'])<=np.linalg.norm(info['extent_m'])+2*tol):
            return dict(status='UNKNOWN',reason='possible_payload_separation')
        stamp=json.loads((store/params['before']/'metadata.json').read_bytes())
        model=WidowXModel(ref['urdf'],stamp['proprioception'])
        if model.opening_fraction is None:return dict(status='UNKNOWN',reason='missing_gripper_state')
        # Never count the fingers themselves as confirmation of the load.
        # Only crop this registration query. The collision scene is unchanged.
        near=actual[cKDTree(points).query(actual)[0]<=2*tol]
        empty=np.empty((0,3))
        actual=ObservedCollision(ref['urdf'],model,SimpleNamespace(points=near,exact_obstacles=True),
                                 empty,protected=empty).points
        if len(np.unique(actual,axis=0))<24:return dict(status='UNKNOWN',reason='insufficient_nonrobot_depth')
    distances=cKDTree(actual).query(points)[0]
    if len(points)<24 or np.median(distances)>2*ref['resolution']:
        return dict(status='UNKNOWN',reason='unregistered_grip_surface')
    for name,floor in [('live_plate',dst.points_m),('registered_plate',plate_reference(store,params,dst))]:
        if floor is None:continue
        check,_,_=plate_projection(floor,points,held['plate_overlap'],drop_point=ref['position'],correction=False)
        ok=check['area_ok'] and check['tcp_over_plate'] and check['bottom_gap_m']>=0
        check.update(basis='registered_grip',surface_source=name,action='open' if ok else 'hold',
                     median_error_m=float(np.median(distances)),matched=int(sum(distances<=2*ref['resolution'])))
        if ok:break
    return dict(status='PASS' if ok else 'UNKNOWN',reason='plate_open' if ok else 'outside_release_area',
                plate_check=check)


def opening_surface(store,params,dst):
    """Choose the best measured connected floor, independently of the payload footprint."""
    from transfer_planning import plate_reference,plate_projection
    ref=params.get('_plate_reference') or {}
    if not ref.get('views'):return plate_reference(store,params,dst),None
    best=None
    count=0
    source=None
    for view in [ref,*ref['views']]:
        candidate=dict(view,resolution=ref['resolution'])
        try:
            floor=plate_reference(store,dict(params,_plate_reference=candidate),dst)
            if floor is None:continue
            # The zero-load projection only extracts the measured inner surface.
            _,flat,_=plate_projection(floor,None,params['_held']['plate_overlap'],
                                      drop_point=floor[0],correction=False)
        except (OSError,ValueError):
            continue
        if len(flat)>count:
            best,count,source=floor,len(flat),view['frame']
    return best,source


def plan(store, params, load, segment):
    if params['operation']=='plate_overlap':
        from transfer_planning import immediate_plate,plate_reference
        key=params['before']
        stamp=json.loads((store/key/'metadata.json').read_bytes())
        held=params['_held']
        dst,info=detection(store,key,params['destination_id'])
        if info['observation_id']!=key or info['step']!=stamp['step']:
            raise ValueError('plate_observation_mismatch')
        shared=False
        if held.get('payload'):
            _,xyz=load(store/key)
            try:
                target,scene=payload_scene(store,key,xyz,stamp,held['payload'],held['grip_operation_id'],plate=True)
            except ValueError as exc:
                # A duplicate label vetoes carving collision inputs, not a
                # stationary projection. Reuse the reached-transit check with
                # both the live source footprint and TCP on the plate.
                transit=held.get('reached_transit')
                primary=held['payload']['members'][0]
                if (str(exc)!='no_confirmed_payload_surface' or not transit or
                        not transit.get('instance') or transit['instance']!=primary['instance_id']
                        or transit['producer']!=primary['object_id']):raise
                shared=True
                held=dict(held,payload=None,registered_grip=None,
                          reached_transit=dict(transit,require_live_overlap=True))
        if not held.get('payload'):
            if held.get('registered_grip'):return registered_plate_check(store,params,dst,load)
            transit=held.get('reached_transit')
            if not transit:return dict(status='UNKNOWN',reason='no_confirmed_payload_surface')
            from transfer_planning import plate_projection
            points=None
            if transit['instance']:
                observed,src=detection(store,key,transit['instance'])
                if src['observation_id']!=key or src['step']!=stamp['step'] or src['object_id']!=transit['producer']:
                    raise ValueError('target_observation_mismatch')
                points=observed.points_m
            # The visible surface may have rotated away from the grasp. Never use
            # it to carve obstacles, infer a hold or certify successful placement.
            check,_,_=plate_projection(dst.points_m,points,held['plate_overlap'],
                                      correction=False,drop_point=transit['tcp'])
            need_area=transit.get('require_live_overlap',False)
            inside=check['tcp_over_plate'] and (not need_area or check['area_ok'])
            surface='live_plate'
            if not inside:
                ref=plate_reference(store,params,dst)
                if ref is not None:
                    prior,_,_=plate_projection(ref,points if need_area else None,held['plate_overlap'],
                                               correction=False,drop_point=transit['tcp'])
                    if prior['tcp_over_plate'] and (not need_area or prior['area_ok']):
                        if need_area:check=prior
                        inside=True
                        surface='registered_plate'
            return dict(status='PASS' if inside else 'UNKNOWN',
                        reason='reached_transit_over_plate' if inside else (
                            'outside_release_area' if check['tcp_over_plate'] else 'tcp_outside_plate'),
                        plate_check=dict(basis='measured_transit',surface_source=surface,shared_surface=shared,
                            require_live_overlap=need_area,tcp_over_plate=bool(inside or check['tcp_over_plate']),
                            visible_target_overlap=check['overlap'],overlap=None,threshold=held['plate_overlap'],
                            area_ok=None,action='open' if inside else 'hold'))
        if held['payload'].get('projection_only'):
            scene.payload_stats.update(projection_only=True,
                source_error_m=held['payload']['source_error_m'],jaw_distance_m=held['payload']['jaw_distance_m'])
        reference,source=opening_surface(store,params,dst)
        result=immediate_plate(held,target,dst,scene,reference)
        if source and result['plate_check'].get('surface_source')=='registered_plate':
            result['plate_check']['reference_artifact']=source
        # A refused stationary open can yield one independently checked
        # continuation. Never dispatch here and never plan from an old mask.
        if (result['reason']=='outside_release_area' and params.get('correct_transit')
                and not held['payload'].get('projection_only')):
            from transfer_planning import plate_projection
            frame=held['payload']
            floor=reference if reference is not None else dst.points_m
            _,_,offset=plate_projection(floor,target.points_m,held['plate_overlap'])
            if offset is not None and np.linalg.norm(offset)>0:
                tcp=np.array(frame['position'])
                # Keep height. Require the new aim to pass the projection check
                # as well as the full path check. Recheck on arrival.
                aim=tcp+offset
                aim[2]=tcp[2]
                route=params['correct_transit']
                pose=dict(position_m=tcp.tolist(),orientation_xyzw=frame['orientation'],speed_scale=1.)
                revised=dict(route,resume_from=pose,transit=dict(pose,position_m=aim.tolist()))
                revised.pop('clearance',None)
                check=check_selected_scene(store,dict(params,route=revised,stage='transit',
                    episode=stamp['episode_id'],step=stamp['step'],destination_frame=key,
                    destination=params['destination_id'],instance=frame['members'][0]['instance_id'],
                    payload=frame,grip_operation_id=held['grip_operation_id']),load)
                result['plate_check']['correction']=check['reason']
                if check['status']=='PASS':
                    result['replacement']={k:revised[k] for k in ('resume_from','transit')}
        return result
    if params['operation']=='selected_scene':
        return check_selected_scene(store,params,load)
    if params['operation']=='local_retreat':
        return local_retreat(store,params,load)
    kind = params['operation']
    image, xyz = load(store/params['before'])
    if xyz is None:
        raise ValueError('depth_unavailable')
    if kind=='perception.locate':
        # The kernel already tested the current stream masks against the requested
        # region. A single supplemental segmentation can disambiguate by mask IoU.
        if params.get('_supplement_instances'):
            mask=segment(image,params['target'])
            matched=[]
            overlapping=False
            for candidate in params['_supplement_instances']:
                key=candidate['instance_id']
                _,info=detection(store,params['before'],key)
                if (info['observation_id']!=params['before'] or info['instance_id']!=key
                        or info['object_id']!=candidate['object_id']):
                    raise ValueError('stale_stream_instance')
                original=cv2.imread(str(store/info['mask_ref']),0)>0
                intersection=np.count_nonzero(original & mask)
                overlapping |= bool(intersection)
                if intersection>=.80*np.count_nonzero(original | mask):matched.append(info)
            if len(matched)==1:return dict(matched[0],world_state_hit=True)
            if overlapping or any(c['reason']!='seed_outside_mask' for c in params['_supplement_instances']):
                return dict(status='UNKNOWN',reason='ambiguous_object_track_in_current_frame')
            # A genuinely separate detection can use the same mask without a second inference.
            segment=lambda image,region:mask
        cached=[]
        for key in params.get('_stream_instances',[]):
            _,info=detection(store,params['before'],key)
            if (info['observation_id']==params['before'] and info['instance_id']==key
                    and info['object_id']==params.get('object_id')):cached.append(info)
        if len(cached)==1:
            return dict(cached[0],world_state_hit=True)
        if len(cached)>1:
            return dict(status='UNKNOWN',reason='ambiguous_object_track_in_current_frame')
        if params.get('confirm_stationary'):
            from instance_tracking import stationary_mask
            key=params.get('object_id')
            prior=next((r for r in params.get('_tracks',[]) if key and r.get('object_id')==key),None)
            if not prior or prior.get('carry'):
                return dict(status='UNKNOWN',reason='missing_static_reference')
            _,source=detection(store,prior['observation_id'],prior['instance_id'])
            check=stationary_mask(store,source,image,xyz,json.loads((store/params['before']/'metadata.json').read_text()),
                                  load,visibility_check=True)
            if check is None:
                return dict(status='UNKNOWN',reason='surface_changed_or_occluded')
            # A consistency test does not create a new segmentation or authorize planning.
            return dict(status='PASS',reason='surface_stationary',confirmed_id=key,
                        reference=prior['instance_id'],current_frame=params['before'],quality=check[1])
        if 'object_id' in params:
            _,info=resolve_instance(store,params['before'],params['object_id'],params.get('_tracks',[]),image,xyz,load,segment)
            return info
        info=measure(store,params,image,xyz,segment)
        return write_instance(store,associate_region(store,info,params.get('_tracks',[]),image,xyz,load))
    if kind=='geometry.spatial_relation':
        resolve=lambda key:resolve_instance(store,params['before'],key,params.get('_tracks',[]),image,xyz,load,segment)
        obj,info=resolve(params['instance_id'])
    else:
        obj, info = detection(store,params.get('object_frame',params['before']),params['instance_id'])
    span = .074  # Installed Simpler WidowX harness ArmConfig.max_span_m
    scene = Scene(xyz)
    result = dict(status='PASS', method=kind, frame_id='base', instance_id=params['instance_id'],
                  observation_id=params['before'], collision_check='observed_depth_only', ik='unverified')
    metadata=json.loads((store/params['before']/'metadata.json').read_text())
    confirm_recovery_pose(metadata,params.get('_measured_recovery_pose'))
    yaw=params.get('yaw_rad',metadata.get('proprioception',{}).get('commanded_yaw_rad',0.))
    model=None
    if params.get('_urdf') and kind in ('grasp.plan','placement.plan','motion.plan','push.plan'):
        try:
            from ladder_kinematics import WidowXModel
            model=WidowXModel(params['_urdf'],metadata['proprioception'])
        except (ImportError,ValueError,KeyError,OSError) as exc:
            result['ik_reason']=str(exc)
    if kind=='grasp.plan':
        choices=grasp_sections(obj,info['support_z_m'],span,scene.points,samples=5 if 'section' in params else 9)
        if 'section' in params:choices=[c for c in choices if c['section_index']==params['section']]
        excluded=params.get('exclude_sections',[])
        candidates=[]
        for c in choices:
            if c['section_index'] in excluded:continue
            if rejected_contact(c,obj,info.get('object_id'),params.get('_rejected',[])):continue
            x,y,z=c['position_m']
            above=[x,y,z+LIFT_M]
            max_pitch=min(np.pi/8,np.arctan2(max(0.,c['support_clearance_m']-MIN_ABOVE_SUPPORT_M),span/2))
            for yaw_choice in (obj.yaw_rad, float((obj.yaw_rad+2*np.pi)%(2*np.pi)-np.pi)):
                pose=model.select([c['position_m'],above],yaw_choice,max_pitch=max_pitch) if model else None
                if pose:
                    candidates.append(dict(**c,**pose,approach_m=above,inspection_m=above))
                    break
            if len(candidates)>=params.get('top_k',3):break
        if not candidates:
            return dict(status='UNKNOWN',reason='no_ik_confirmed_grasp' if model else 'missing_calibrated_joint_feedback',
                        candidates=[],geometric_candidates=choices)
        result.update(candidates[0])
        result.update(recovery_operation=params.get('_feedback_operation'),candidates=candidates,sections=obj.cross_section_m(),object_id=info.get('object_id',info['instance_id']))
        if params.get('destination_id'):
            from transfer_planning import complete_plans
            return complete_plans(store,params,info,obj,scene,model,metadata,result)
    elif kind=='motion.plan':
        start,end = np.asarray(params['start_m']),np.asarray(params['end_m'])
        radius = max(PLACE_CLEARANCE_M,.5*np.linalg.norm(obj.extent_m[:2]))
        samples = max(2,int(np.ceil(np.linalg.norm(start[:2]-end[:2])/radius))+1)
        heights = scene.column_top(np.linspace(start[:2],end[:2],samples),radius,np.nan)
        if not np.isfinite(heights).all():
            raise ValueError('unobserved_path_column')
        z = max(start[2], end[2], np.max(heights)+obj.extent_m[2]+PLACE_CLEARANCE_M)
        waypoints=[[*start[:2],z],[*end[:2],z],end.tolist()]
        if not model:return dict(status='UNKNOWN',reason='missing_calibrated_joint_feedback')
        poses=[]
        for waypoint in waypoints:
            pose=model.select([waypoint],yaw,preferred_pitch=poses[-1]['pitch_rad'] if poses else 0.)
            if not pose:return dict(status='UNKNOWN',reason='unreachable_transfer_pose',position_m=waypoint)
            poses.append(dict(position_m=waypoint,**pose))
        result.update(clearance_z_m=z,waypoints=waypoints,waypoint_poses=poses,ik='feasible')
    else:
        dst,dst_info = resolve(params['destination_id']) if kind=='geometry.spatial_relation' else detection(store,params['before'],params['destination_id'])
        if kind=='geometry.spatial_relation':
            if params['instance_id']==params['destination_id'] or info.get('object_id',info['instance_id'])==dst_info.get('object_id',dst_info['instance_id']):
                raise ValueError('relation_requires_distinct_instances')
            masks=[cv2.imread(str(store/i['mask_ref']),cv2.IMREAD_GRAYSCALE) for i in (info,dst_info)]
            if any(m is None for m in masks):raise ValueError('missing_relation_mask')
            if np.count_nonzero(masks[0]&masks[1])>=.85*max(1,np.count_nonzero(masks[0]|masks[1])):
                raise ValueError('indistinguishable_instance_masks')
            contour=cv2.convexHull(dst.points_m[:,:2].astype('float32'))
            pts=obj.points_m[::max(1,len(obj.points_m)//1000)]
            overlap=np.mean([cv2.pointPolygonTest(contour,tuple(map(float,p[:2])),False)>=0 for p in pts])
            contact={}
            gap=support_surface(obj,dst,contact=contact) if overlap>=.05 else None
            status='FAIL' if overlap<.05 else 'UNKNOWN'
            if overlap>.9 and gap is not None and abs(gap)<=.006:
                status='PASS'
            feedback=metadata.get('proprioception',{})
            clearance=None
            if 'flange_pose_base' in feedback and 'flange_tip_offset' in feedback:
                flange=np.asarray(feedback['flange_pose_base'])
                tip=flange[:3,3]+flange[:3,:3]@feedback['flange_tip_offset']
                clearance=float(np.min(np.linalg.norm(obj.points_m-tip,axis=1)))
            if gap is not None:result['vertical_gap_m']=gap
            result.update(status=status,relation='supported_by',footprint_overlap=float(overlap),
                          measured_tip_clearance_m=clearance,gripper_clearance_bound_m=span+.005,
                          instance_ids=[info['instance_id'],dst_info['instance_id']],
                          object_ids=[i.get('object_id',i['instance_id']) for i in (info,dst_info)],
                          source_name=obj.name,destination_name=dst.name,source_region=info['region'],destination_region=dst_info['region'],
                          source_mask=info['mask_ref'],destination_mask=dst_info['mask_ref'],reason='observed_footprint_and_surface_gap')
            if params.get('_plate_release'):
                if clearance is None:return dict(status='UNKNOWN',reason='missing_measured_retreat')
                result.update(plate_outcome(obj.points_m,dst.points_m,tip,params['_plate_release'],gap,
                                            observed_support=status=='PASS',
                                            settled=settled_on_plate(params['_plate_release'],info,gap,overlap,contact)))
                if overlap>.9 and result['status']=='FAIL':
                    result.update(status='UNKNOWN',reason='plate_support_uncertain')
        elif kind=='placement.plan':
            if params.get('_held'):
                from transfer_planning import is_plate
                if is_plate(dst.name) and not params['_held'].get('replan_transport'):
                    query=dict(params,operation='plate_overlap')
                    return plan(store,query,load,segment)
            if not model:return dict(status='UNKNOWN',reason='missing_calibrated_joint_feedback')
            if params.get('_held'):
                from transfer_planning import remaining_plan
                held=params['_held']
                if not held.get('payload'):
                    return dict(status='UNKNOWN',reason='no_confirmed_payload_surface')
                target,scene=payload_scene(store,params['before'],xyz,metadata,held['payload'],held['grip_operation_id'],model=model)
                return remaining_plan(params,info,target,dst,dst_info,scene,model,metadata)
            point,above,orientation=placement_candidate(scene,obj,dst,model,yaw)
            result.update(release_m=point, approach_m=above, retreat_m=above,**orientation)
        elif kind=='push.plan':
            delta = dst.center_m[:2]-obj.center_m[:2]
            length = np.linalg.norm(delta)
            if length<PLACE_CLEARANCE_M:
                raise ValueError('no_distinct_push_direction')
            heading = delta/length
            radius = .5*max(obj.extent_m[:2])
            floor = info['support_z_m']
            z = max(floor+MIN_ABOVE_SUPPORT_M,min(floor+.3*(obj.top_m-floor),obj.foot_near(obj.center_m[:2],radius)))
            result.update(start_m=[*(obj.center_m[:2]-heading*(radius+.04)),z],
                          end_m=[*(dst.center_m[:2]-heading*radius),z])
    positions = [result[k] for k in ('position_m','approach_m','inspection_m','release_m','retreat_m','start_m','end_m') if k in result]
    for p in positions+result.get('waypoints',[]):
        if np.any(np.asarray(p)<[-.35,-.35,0]) or np.any(np.asarray(p)>[.55,.35,.4]):
            raise ValueError('candidate_outside_configured_workspace')
    if model is not None and kind=='push.plan':
        poses=positions+result.get('waypoints',[])
        yaw=result.get('yaw_rad',yaw)
        checks={}
        for pose in poses:
            k=tuple(pose)
            if k not in checks:checks[k]=model.solve(pose,yaw)
        result['kinematics']=[dict(position_m=list(k),**v) for k,v in checks.items()]
        result['ik']='feasible' if all(c['status']=='FEASIBLE' for c in checks.values()) else 'unresolved'
        if result['ik']=='unresolved':
            result.update(status='UNKNOWN',reason='bounded_ik_did_not_confirm_candidate')
    return result

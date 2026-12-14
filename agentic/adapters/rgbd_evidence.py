"""CPU worker for registered RGB-D artifacts. No model, simulator or device access."""
import json
import sys
from pathlib import Path

import numpy as np


def unknown(reason, **measurements):
    return dict(status='UNKNOWN', reason=reason, measurements=measurements)


def load_frame(folder):
    import cv2
    image = cv2.imread(str(folder/'frame.jpg'))
    if image is None:
        raise ValueError('RGB artifact unavailable')
    archive = folder/'rgbd.npz'
    if not archive.is_file():
        return image, None
    with np.load(archive, allow_pickle=False) as d:
        depth, k, transform = d['depth_m'], d['intrinsics'], d['base_from_camera']
    h,w = image.shape[:2]
    dh,dw = depth.shape
    y,x = np.indices((h,w))
    u,v = x*dw/w,y*dh/h
    z = depth[np.minimum(np.rint(v).astype(int),dh-1),np.minimum(np.rint(u).astype(int),dw-1)]
    xyz = np.stack(((u-k[0,2])*z/k[0,0],(v-k[1,2])*z/k[1,1],z),axis=-1)
    xyz[z<=0] = np.nan
    return image, xyz@transform[:3,:3].T + transform[:3,3]


def segment(image, target):
    import cv2
    left,top,right,bottom = target['bounds']
    x,y = target['pixel']
    h,w = image.shape[:2]
    if not 0<=left<x<right<w or not 0<=top<y<bottom<h:
        raise ValueError('Invalid target region')
    mask = np.zeros((h,w),np.uint8)
    models = [np.zeros((1,65),np.float64) for _ in range(2)]
    cv2.setRNGSeed(0)
    cv2.grabCut(image,mask,(left,top,right-left+1,bottom-top+1),*models,4,cv2.GC_INIT_WITH_RECT)
    _,labels = cv2.connectedComponents((mask & 1).astype(np.uint8))
    component = (labels == labels[y,x]) if labels[y,x] else np.zeros_like(mask,dtype=bool)
    if np.count_nonzero(component)<24:
        raise ValueError('Selected pixel has no resolved foreground component')
    return component


def appearance(image):
    import cv2
    # Compare empirical foreground/background distributions in Lab space.
    lab = cv2.cvtColor(image,cv2.COLOR_BGR2LAB).astype(np.int32)//16
    return (lab[:,:,0]*16+lab[:,:,1])*16+lab[:,:,2]


def instance_mask(frame, target):
    """Use the immutable mask bound to this observation. Ignore caller-supplied file paths."""
    import cv2
    key=target['instance_id']
    if not isinstance(key,str) or len(key)!=32 or any(c not in '0123456789abcdef' for c in key):
        raise ValueError('invalid_instance_id')
    folder=frame/('instance-'+key)
    if any(p.is_symlink() for p in (folder,folder/'instance.json',folder/'mask.png')):
        raise ValueError('invalid_instance_path')
    info=json.loads((folder/'instance.json').read_text())
    stamp=json.loads((frame/'metadata.json').read_text())
    if (info.get('observation_id')!=frame.name or info.get('instance_id')!=key or
            info.get('object_id')!=target.get('object_id') or info.get('frame_id')!='base' or
            info.get('step')!=stamp.get('step') or info['region']['pixel']!=target['pixel']):
        raise ValueError('source_instance_mismatch')
    mask=cv2.imread(str(folder/'mask.png'),cv2.IMREAD_GRAYSCALE)
    if mask is None:raise ValueError('source_mask_missing')
    return mask>0,info


def table_evidence(frame, info, xyz, after, region, baseline, colored, tip, resolution):
    """Check the former support footprint and search the visible table, in base metres."""
    support=float(info['support_z_m'])
    height=float(info['extent_m'][2])
    if not np.isfinite([support,height]).all() or height<=0:
        return {'table_status':'unknown'}
    # Separate the measured support from the object's thickness. The projected footprint
    # is different from the visible upper surface, especially for oblique cameras.
    tol=resolution  # Existing device resolution, for reporting depth counts only.
    sample=xyz[region & np.isfinite(xyz).all(axis=2) & (xyz[:,:,2]>support+tol)].copy()
    if len(sample)<24:return {'table_status':'unknown'}
    sample[:,2]=support
    with np.load(frame/'rgbd.npz',allow_pickle=False) as d:
        tf,k=d['base_from_camera'],d['intrinsics']
        dh,dw=d['depth_m'].shape
    h,w=region.shape
    rays=((sample-tf[:3,3])@tf[:3,:3])@k.T
    if not np.isfinite(rays).all() or np.any(rays[:,2]<=0):return {'table_status':'unknown'}
    u,v=np.rint(rays[:,:2]/rays[:,2:]*[w/dw,h/dh]).astype(int).T
    if np.any((u<0)|(v<0)|(u>=w)|(v>=h)):return {'table_status':'unknown'}
    footprint=np.zeros_like(region)
    footprint[v,u]=True
    near=np.linalg.norm(sample[:,:2]-tip[:2],axis=1)<=min(info['extent_m'][:2])/2
    at_contact=np.zeros_like(region)
    at_contact[v[near],u[near]]=True
    plane=np.abs(after[:,:,2]-support)<=tol
    exposed=int((plane & footprint).sum())
    contact_exposed=int((plane & at_contact).sum())
    fcount=int(footprint.sum())
    ccount=int(at_contact.sum())
    # Visibility is descriptive. In particular occluded pixels are not vacant.
    valid=np.isfinite(after).all(axis=2)
    on_table=colored & (after[:,:,2]>support+tol) & (after[:,:,2]<=support+height+tol)
    old=baseline & ~region & (xyz[:,:,2]>support+tol) & (xyz[:,:,2]<=support+height+tol)
    new=on_table & ~old
    import cv2
    count,_,stats,_=cv2.connectedComponentsWithStats(new.astype(np.uint8))
    largest=max(stats[1:],key=lambda row:row[4]) if count>1 else None
    return dict(support_z_m=support,support_tolerance_m=tol,footprint_pixels=fcount,
                exposed_support_pixels=exposed,contact_pixels=ccount,exposed_contact_pixels=contact_exposed,
                invalid_depth_pixels=int((footprint & ~valid).sum()),
                elevated_or_occluding_pixels=int((footprint & (after[:,:,2]>support+tol)).sum()),
                new_table_appearance_pixels=int(new.sum()),existing_table_appearance_pixels=int(old.sum()),
                largest_new_table_patch_xywh_pixels=largest.tolist() if largest is not None else None,
                source_mask_exposed_pixels=int((region & plane).sum()),source_mask_pixels=int(region.sum()))


def empty_segment_clear(frame, xyz, pose, waypoint, urdf):
    """Recheck the one already planned observation segment with the source left on the table."""
    from instance_geometry import Scene
    from ladder_kinematics import WidowXModel
    from observed_collision import ObservedCollision
    from scipy.spatial.transform import Rotation
    state=json.loads((frame/'metadata.json').read_text())['proprioception']
    model=WidowXModel(urdf,state)
    # Unlike the loaded plan, exclude no target points from the original scene.
    collision=ObservedCollision(urdf,model,Scene(xyz),np.empty((0,3)))
    p=np.asarray(pose['position_m'])
    d=np.asarray(waypoint['position_m'])-p
    start=Rotation.from_quat(pose['orientation_xyzw'])
    angle=(Rotation.from_quat(waypoint['orientation_xyzw'])*start.inv()).as_rotvec()
    # Same sampling and joint continuity as transfer_routes.refine_paths.
    steps=max(1,int(np.ceil(max(np.linalg.norm(d)/.025,np.linalg.norm(angle)/.16))))
    prev=None
    for a in np.linspace(0,1,steps+1):
        ik=model.solve_rotation(p+a*d,(Rotation.from_rotvec(a*angle)*start).as_matrix())
        if ik['status']!='FEASIBLE':return False
        q=np.asarray(ik['joints_rad'])
        if prev is not None and np.max(np.abs(q-prev))>1.25:return False
        if not collision.arm_clear(q,0.):return False
        prev=q
    return True


def native_depth(folder):
    """One base-frame point per native depth sample, independent of RGB size."""
    with np.load(folder/'rgbd.npz', allow_pickle=False) as data:
        depth, k, tf = (np.asarray(data[key], dtype=float)
                        for key in ('depth_m', 'intrinsics', 'base_from_camera'))
    if (depth.ndim != 2 or k.shape != (3, 3) or tf.shape != (4, 4)
            or not np.isfinite(k).all() or not np.isfinite(tf).all()
            or min(k[0, 0], k[1, 1]) <= 0):
        raise ValueError('invalid_depth_calibration')
    valid = np.isfinite(depth) & (depth > 0)
    if valid.sum() < 200:
        raise ValueError('insufficient_depth')
    v, u = np.indices(depth.shape)
    z = np.where(valid, depth, 0)
    rays = np.stack(((u-k[0, 2])/k[0, 0], (v-k[1, 2])/k[1, 1], np.ones_like(z)), -1)
    return (rays*z[..., None]) @ tf[:3, :3].T + tf[:3, 3], valid, k, tf


def occupied_samples(frame, contact, top):
    points, valid = frame[:2]
    height = points[..., 2]
    radius = np.linalg.norm(points[..., :2] - contact[:2], axis=-1)
    ring = valid & (radius > .04) & (radius < .08) & (height < top)
    support = float(np.quantile(height[ring], .10)) if ring.sum() >= 30 else -np.inf
    region = valid & (radius < .03) & (height < top)
    return region & (height > support + .004), region, support


def occupancy_change(before, after, unavailable=0):
    if before < 12:
        return None
    if after / before >= .70:
        return False
    if (after + unavailable) / before <= .35:
        return True
    return None


def assess_grasp(gone, fingers):
    if gone is False:
        return 'FAIL'
    if gone is True and fingers is True:
        return 'PASS'
    return 'UNKNOWN'


def depth_grasp(store, params):
    data = params['target']['_inspection']
    contact, lifted = params['positions']
    top = min(contact[2] + .03, lifted[2] - .02)
    fingers = data['fingers_stopped_on_something']
    m = dict(verification_algorithm='depth_occupancy_v2', count_before=None, count_after=None,
             unavailable_source_rays=None, occupancy_ratio=None, possible_occupancy_ratio=None,
             dense_raw_gone=None, dense_raw_status='UNKNOWN', object_gone=None,
             fingers_stopped_on_something=fingers, depth_evidence_valid=False, band_top_m=top)
    reason = 'inconclusive_occupancy'
    try:
        first, last = (native_depth(store/params[key]) for key in ('before', 'after'))
        if (first[1].shape != last[1].shape or not np.array_equal(first[2], last[2])
                or not np.array_equal(first[3], last[3])):
            raise ValueError('incomparable_depth_frames')
        if data.get('supplemental_transport_check'):
            raise ValueError('source_occupancy_cannot_confirm_transport')
        if lifted[2] <= contact[2]:
            raise ValueError('no_measured_lift')
        a, region_a, base_a = occupied_samples(first, contact, top)
        b, region_b, base_b = occupied_samples(last, contact, top)
        raw_n, raw_k = int(a.sum()), int(b.sum())
        raw = occupancy_change(raw_n, raw_k)
        supported_a, supported_b = bool(np.isfinite(base_a)), bool(np.isfinite(base_b))
        m.update(support_before=base_a if supported_a else None, support_after=base_b if supported_b else None,
                 support_valid_before=supported_a, support_valid_after=supported_b,
                 support_mode_changed=supported_a != supported_b,
                 dense_raw_count_before=raw_n, dense_raw_count_after=raw_k,
                 dense_raw_gone=raw, dense_raw_status=assess_grasp(raw, fingers))
        # A change of counting method alone must not register a pickup.
        # If either ring is sparse, compare both frames without surface subtraction.
        if supported_a != supported_b:
            a, b = region_a, region_b
        n, k = int(a.sum()), int(b.sum())
        u = int(np.count_nonzero(a & (~last[1] | (last[0][..., 2] >= top))))
        m.update(count_before=n, count_after=k, unavailable_source_rays=u,
                 occupancy_ratio=k/n if n else None,
                 possible_occupancy_ratio=(k+u)/n if n else None)
        if n < 12:
            raise ValueError('insufficient_source_occupancy')
        if not region_b.any():
            raise ValueError('source_region_unobserved')
        if supported_a and supported_b and top <= base_b + .004:
            raise ValueError('unseparated_height_band')
        gone = occupancy_change(n, k, u)
        m.update(object_gone=gone, depth_evidence_valid=True)
        if gone is None and k/n <= .35:
            reason = 'occupancy_uncertain_due_to_occlusion'
    except (ValueError, KeyError, OSError) as exc:
        reason = str(exc)
    status = assess_grasp(m['object_gone'], fingers)
    if status == 'PASS':
        reason = 'source_cleared_and_fingers_stable'
    elif status == 'FAIL':
        reason = 'source_still_occupied'
    elif m['object_gone']:
        reason = 'source_cleared_grip_unconfirmed'
    m.update(depth_status=status, depth_reason=reason)
    view = params['target'].get('observation_segment')
    if status == 'UNKNOWN' and view and params.get('_urdf'):
        try:
            source = store/data['source']
            _, xyz = load_frame(source)
            m['empty_segment_clear'] = empty_segment_clear(
                source, xyz, view['pose'], view['waypoint'], params['_urdf'])
        except (ImportError, ValueError, KeyError, OSError, TypeError):
            m['empty_segment_clear'] = False
    return dict(status=status, reason=reason, measurements=m, sam3_inferences=0)


def assess(store, params, segmenter=segment):
    import cv2
    if '_inspection' in params['target']:
        return depth_grasp(store, params)
    # Original comparison remains available for non-LADDER calls and offline baselines.
    before,xyz = load_frame(store/params['before'])
    info=None
    if params['target'].get('instance_id') and params.get('after'):
        region,info=instance_mask(store/params['before'],params['target'])
        if region.shape!=before.shape[:2]:return unknown('source_mask_resolution_mismatch')
    else:
        region=segmenter(before,params['target'])
    x,y = params['target']['pixel']
    if xyz is None:
        return unknown('source_depth_unavailable')
    finite = np.isfinite(xyz).all(axis=2)
    if not finite[y,x] or np.count_nonzero(finite & region)<24:
        return unknown('insufficient_valid_depth')
    contact = xyz[y,x]
    if not params.get('after'):
        return dict(status='PASS',reason='contact_on_segmented_surface',position_m=contact.tolist(),
                    mask_pixels=int(region.sum()),frame_id='base')
    after,xyz2 = load_frame(store/params['after'])
    if xyz2 is None or before.shape!=after.shape:
        return unknown('paired_depth_unavailable')
    a,b = np.asarray(params['positions'],dtype=float)
    delta = b-a
    if not np.isfinite([a,b]).all():
        return unknown('pose_unavailable')
    codes=appearance(before)
    ring=cv2.dilate(region.astype(np.uint8),np.ones((11,11),np.uint8)).astype(bool) & ~region
    fg=np.bincount(codes[region],minlength=4096)/region.sum()
    bg=np.bincount(codes[ring],minlength=4096)/max(1,ring.sum())
    distinctive=(fg>0.005) & (fg>4*bg)
    selected=distinctive[codes] & region & finite
    if selected.sum()<max(24,0.20*region.sum()):
        return unknown('appearance_ambiguous')
    points=xyz[selected]
    center=np.median(points,axis=0)
    radius=float(np.quantile(np.linalg.norm(points-center,axis=1),.90))
    # Distinct source and lifted support volumes are necessary for this test.
    pixel_scale=np.nanmedian(np.linalg.norm(xyz[:,1:]-xyz[:,:-1],axis=2)[region[:,1:]])
    if not np.isfinite(pixel_scale):
        return unknown('metric_resolution_unknown')
    radius=max(radius*1.35,4*pixel_scale)
    displacement=float(np.linalg.norm(delta))
    if displacement<=0:
        return unknown('inspection_motion_missing')
    axis=delta/displacement
    axial_extent=max(4*pixel_scale,float(np.quantile(np.abs((points-center)@axis),.90)))
    if delta[2]<=2*axial_extent:
        return unknown('inspection_does_not_separate_hypotheses',radius_m=radius,lift_m=float(delta[2]))
    colored=distinctive[appearance(after)] & np.isfinite(xyz2).all(axis=2)
    baseline=distinctive[codes] & finite
    expected=center+delta
    def count(cloud,mask,point):
        offsets=cloud[mask]-point
        # Along the measured motion the two test volumes must be disjoint,
        # irrespective of the object's longer dimension across that motion.
        return int(np.count_nonzero((np.linalg.norm(offsets,axis=1)<radius)
                                    & (np.abs(offsets@axis)<.5*displacement)))
    n=max(1,count(xyz,selected,center))
    occupied=count(xyz,baseline,expected)/n
    moved=count(xyz2,colored,expected)/n
    stayed=count(xyz2,colored,center)/n
    measurements=dict(source_pixels=n,source_retained=stayed,at_lifted_pose=moved,
                      preexisting_at_lifted_pose=occupied,radius_m=radius,lift_m=float(delta[2]))
    if info and params['target'].get('position_resolution_m'):
        measurements.update(table_evidence(store/params['after'],info,xyz,xyz2,region,baseline,colored,a,
                                           params['target']['position_resolution_m']))
    if occupied>.12:
        return unknown('lifted_volume_preoccupied',**measurements)
    source_at_grip=np.linalg.norm(contact-a)<=radius
    measurements['source_at_grip']=bool(source_at_grip)
    if source_at_grip and .35<=moved<=2.8 and stayed<.16:
        return dict(status='PASS',reason='source_vacated_and_instance_moved_with_tip',measurements=measurements)
    if .65<=stayed<=1.65 and moved<.12:
        return dict(status='FAIL',reason='target_remains_at_source_after_inspection',measurements=measurements)
    view=params['target'].get('observation_segment')
    if view and params.get('_urdf'):
        try:
            measurements['empty_segment_clear']=empty_segment_clear(
                store/params['before'],xyz,view['pose'],view['waypoint'],params['_urdf'])
        except (ImportError,ValueError,KeyError,OSError,TypeError):
            measurements['empty_segment_clear']=False
    return unknown('partial_or_conflicting_instance_track',**measurements)


if __name__=='__main__':
    import cv2
    cv2.setNumThreads(1)
    try:
        params=json.load(sys.stdin)
        if 'operation' in params:
            from instance_geometry import plan
            result=plan(Path(sys.argv[1]),params,load_frame,segment)
        else:
            result=assess(Path(sys.argv[1]),params)
    except (ValueError, OSError, KeyError, TypeError, cv2.error) as exc:
        result=unknown(str(exc))
    print(json.dumps(result,allow_nan=False))

"""Bounded complete-operation search on observed surfaces. Never issues an actuator command."""
import math
import cv2
import numpy as np
from scipy.spatial.transform import Rotation
from control_cost import interpolation_fits
from ladder_geometry import PLACE_CLEARANCE_M,MIN_ABOVE_SUPPORT_M


def measured_support(sites, radius, destination_points, scene):
    from scipy.spatial import cKDTree
    tree = cKDTree(destination_points[:, :2])
    heights = scene.column_top(sites, radius, np.nan)
    for i, indices in enumerate(tree.query_ball_point(sites, radius)):
        if len(indices) < 3:
            heights[i] = np.nan
            continue
        surface = float(np.percentile(destination_points[indices, 2], 90))
        # A return above this object is an obstacle, never a supporting surface.
        # Keep unclassified geometry in the scene used by every path check.
        if not np.isfinite(heights[i]) or abs(heights[i] - surface) > MIN_ABOVE_SUPPORT_M:
            heights[i] = np.nan
        else:
            heights[i] = max(surface, heights[i])
    return heights


def prefer_short_turn(ranked, candidate, start_rot):
    """Tie-break only independently admitted orientations of the very same grasp."""
    def distance(item,c):
        return (item.get('rotation_distance_rad',c['wrist_turn_rad']),
                item.get('joint_distance_rad',0.),item.get('translation_distance_m',0.))
    chosen=[]
    first={}
    for item in ranked:
        c=candidate(item)
        site=c.get('contact_site')
        if site is None:
            chosen.append(item)
            continue
        angle=float((start_rot.inv()*Rotation.from_quat(c['orientation_xyzw'])).magnitude())
        c['wrist_turn_rad']=angle
        if site not in first:
            first[site]=len(chosen)
            chosen.append(item)
            continue
        index=first[site]
        previous=candidate(chosen[index])
        if not all(math.isclose(previous[k],c[k],rel_tol=0.,abs_tol=1e-10)
                   for k in ('reliability_score','E')):
            chosen.append(item)
            continue
        if distance(item,c) < distance(chosen[index],previous):
            chosen[index]=item
            previous,c=c,previous
        previous['equivalent_orientation']=dict(candidate_id=c['candidate_id'],
                                                 wrist_turn_rad=c['wrist_turn_rad'])
    return chosen


def _natural_sites(dst, target, obstacle,center_hint=None):
    """Five interior drop centres. Rank by edge clearance and observed relief."""
    hull=cv2.convexHull(dst.points_m[:,:2].astype('float32'))
    moments=cv2.moments(hull)
    if not moments['m00']:return []
    mid=np.array([moments['m10'],moments['m01']])/moments['m00']
    if center_hint is not None:mid=center_hint
    radius=cv2.pointPolygonTest(hull,tuple(mid),True)
    # A rim fragment can exclude the real centre. Aim once at the matched
    # centre, keep measured obstacles and remeasure the plate before opening.
    partial=radius<=0 and center_hint is not None
    if radius<=0 and not partial:return []
    basis=Rotation.from_euler('z',target.yaw_rad).as_matrix()[:2,:2]
    footprint=(target.points_m[:,:2]-target.center_m[:2])@basis
    lo,hi=footprint.min(axis=0),footprint.max(axis=0)
    sites=[]
    directions=([0,0],) if partial else ([0,0],[1,0],[-1,0],[0,1],[0,-1])
    # On a populated plate the edge bonus used to outweigh the height of
    # several objects, repeatedly dropping onto a pile. Keep the same five
    # options, spaced across the measured long axis of the carried footprint.
    plate=not partial and is_plate(getattr(dst,'name',''))
    if plate:
        axes=basis.T
        shifts=[np.zeros(2),.36*radius*axes[1],-.36*radius*axes[1],
                .36*radius*axes[0],-.36*radius*axes[0]]
    else:
        shifts=[.36*radius*np.asarray(d) for d in directions]
    for shift in shifts:
        xy=mid+shift
        edge=0. if partial else cv2.pointPolygonTest(hull,tuple(xy),True)
        if edge<=0 and not partial:continue
        # Use the full observed payload box, including overhang. An occupied
        # destination raises the release floor instead of invalidating the site.
        uv=(obstacle.points[:,:2]-xy)@basis
        mask=np.all((uv>=lo-.005)&(uv<=hi+.005),axis=1)
        if not mask.any():continue
        z=max(float(dst.top_m),float(obstacle.points[mask,2].max()))
        cost=z-edge
        if plate:
            # Prefer a low, clear landing area. Penalize overhang using the
            # actual outline rather than the position of the gripper.
            outline=cv2.convexHull((target.points_m[:,:2]-target.center_m[:2]+xy).astype('float32'))
            margin=min(cv2.pointPolygonTest(hull,tuple(pt),True) for pt in outline[:,0])
            cost=z+max(.005-margin,0.)-.1*edge
        sites.append((cost,xy,z,edge))
    return sorted(sites,key=lambda v:v[0])


def support_margins(cloud,height_at,cell):
    """Static ranking from measured returns, not a release or retention test.

    Approximate mass by uniformly weighted surface voxels. At each small tilt
    the first contact is where the cloud-to-scene vertical gap is least.
    Degenerate / unseen contacts cannot establish positive support.
    """
    center=cloud.mean(axis=0)
    result=[]
    for tilt in ([0.,0.,0.],[5.,0.,0.],[-5.,0.,0.],[0.,5.,0.],[0.,-5.,0.]):
        rotated=Rotation.from_rotvec(np.deg2rad(tilt)).apply(cloud-center)
        terrain=height_at(rotated[:,:2]+center[:2])
        visible=np.isfinite(terrain)
        if not visible.any():continue
        gap=rotated[:,2]-terrain
        close=visible & (gap<=gap[visible].min()+cell)
        hull=cv2.convexHull(rotated[close,:2].astype('float32'))
        result.append(cv2.pointPolygonTest(hull,(0.,0.),True) if cv2.contourArea(hull) else 0.)
    return result


def plate_headings(target,free,cell):
    """Keep the measured resting face. Align its long axis with a free strip."""
    yield 0.,target
    from dataclasses import replace
    _,labels,stats,_=cv2.connectedComponentsWithStats(free)
    xy=np.argwhere(labels==1+np.argmax(stats[1:,cv2.CC_STAT_AREA]))
    if len(xy)<3:return
    values,vectors=np.linalg.eigh(np.cov(xy.T))
    if np.diff(np.sqrt(np.maximum(values,0)))[0]<1:return
    heading=math.atan2(*vectors[::-1,-1])
    delta=math.remainder(heading-target.yaw_rad,math.pi)
    if abs(delta)*max(target.extent_m[:2])/2<cell:return
    rotated=Rotation.from_euler('z',delta).apply(target.points_m-target.center_m)
    yield delta,replace(target,points_m=rotated+target.center_m,yaw_rad=target.yaw_rad+delta)


def reserve_plate_space(sites,dst,target,points,remaining,cell,*,obstacle=None,center_hint=None):
    """Compare the existing sites by support now and room for later drops.
    This is a ranking hint only. No synthetic points enter collision or release.
    """
    orient=obstacle is not None
    if not (remaining or orient) or len(sites)<2 or cell<=0:return sites,[]
    floor=dst.points_m
    z=np.quantile(floor[:,2],.1)
    floor=floor[np.abs(floor[:,2]-z)<=cell,:2]
    if len(floor)<24:return sites,[]
    origin=floor.min(0)-2*cell
    shape=np.ceil(np.ptp(floor,axis=0)/cell).astype(int)+5
    if max(shape)>512:return sites,[]
    def grid(xy):return np.rint((xy-origin)/cell).astype(int)
    def paint(canvas,coords,value):
        use=coords[np.all((coords>=0)&(coords<shape),axis=1)]
        canvas[tuple(use.T)]=value
        return len(use)
    free=np.zeros(tuple(shape),np.uint8)
    paint(free,grid(floor),1)
    free=cv2.morphologyEx(free,cv2.MORPH_CLOSE,np.ones((3,3),np.uint8))
    paint(free,grid(points[points[:,2]>z+cell,:2]),0)
    # Reserve one measured placement tolerance around obstacles and the rim.
    free=cv2.erode(free,np.ones((3,3),np.uint8),borderType=cv2.BORDER_CONSTANT,borderValue=0)
    if not free.any():return sites,[]
    def offsets(item):
        xy=item.points_m[:,:2]-item.center_m[:2]
        return np.unique(np.rint(xy/cell).astype(int),axis=0)
    def choices(item):
        xy=offsets(item)
        size=np.ptp(xy,axis=0)+1
        if np.any(size>shape):return
        footprint=np.zeros(tuple(size),np.uint8)
        footprint[tuple((xy-xy.min(0)).T)]=1
        # Counts feasible translations, never rotates a future grasp.
        def count(space):
            return cv2.countNonZero(cv2.erode(space,footprint,borderType=cv2.BORDER_CONSTANT,borderValue=0))
        total=count(free)
        if total:return count,total
    future=list(filter(None,(choices(item) for item in remaining)))
    # Each cell retains the highest measured surface, including existing
    # objects. Missing depth does not create a supporting surface.
    surface=np.full(tuple(shape),-np.inf)
    pixels=grid(points[:,:2])
    use=np.all((pixels>=0)&(pixels<shape),axis=1)
    np.maximum.at(surface,tuple(pixels[use].T),points[use,2])
    margin=cv2.distanceTransform(free,cv2.DIST_L2,5)*cell
    rows=[]
    headings=plate_headings(target,free,cell) if orient else [(0.,target)]
    for turn,item in headings:
        candidates=sites if not turn else _natural_sites(dst,item,obstacle,center_hint)
        body=offsets(item)
        relative=item.points_m-item.center_m
        _,take=np.unique(np.rint(relative/cell),axis=0,return_index=True)
        cloud=relative[take]
        for site in candidates:
            cost,xy,top,edge=site
            at=body+grid(xy)
            after=free.copy()
            inside=paint(after,at,0)
            clear=(int(free.sum())-int(after.sum()))/len(body)
            room=[count(after)/total for count,total in future]
            gap=float(margin[tuple(at.T)].min()) if inside==len(body) else 0.
            def height_at(offset):
                indices=grid(offset+xy)
                valid=np.all((indices>=0)&(indices<shape),axis=1)
                heights=np.full(len(indices),-np.inf)
                heights[valid]=surface[tuple(indices[valid].T)]
                return heights
            margins=support_margins(cloud,height_at,cell)
            supported=sum(m>=cell for m in margins)
            tightest=min(room,default=1.)
            # Prefer flat, robust landings before reserving future positions.
            # The same number of IK candidates and all original checks remain.
            key=(clear==1.,supported,clear,tightest>0,gap>=min(target.extent_m[1:])/2,
                 tightest,sum(room),-abs(turn),-cost)
            rows.append((key,site,dict(center_m=xy.tolist(),clear_fraction=clear,
                        margin_m=gap,remaining_fit_fractions=room,turn_rad=turn,
                        support_margins_m=margins)))
    rows.sort(key=lambda x:x[0],reverse=True)
    # Keep the best original heading as a fallback for reachability.
    best=next(i for i,r in enumerate(rows) if not r[2]['turn_rad'])
    if best>=len(sites):rows[len(sites)-1]=rows[best]
    rows=rows[:len(sites)]
    return [row[1] for row in rows],[row[2] for row in rows]


def landing_surface(target,xy,turn,points,resolution):
    """Local upper surface under the rotated load, including prior placements."""
    from scipy.spatial import cKDTree
    footprint=Rotation.from_euler('z',turn).apply(target.points_m-target.center_m)[:,:2]+xy
    near=points[np.all((points[:,:2]>=footprint.min(0)-resolution)&
                       (points[:,:2]<=footprint.max(0)+resolution),axis=1)]
    near=near[np.isfinite(near).all(axis=1)]
    distances=cKDTree(footprint).query(near[:,:2],distance_upper_bound=resolution)[0]
    heights=near[np.isfinite(distances),2]
    if len(heights)<3:return None
    # Use the same upper quantile as measured_support. A stray high
    # return remains a collision obstacle but cannot support the load.
    band=heights[heights<=np.percentile(heights,90)+resolution]
    if len(band)>=3:return float(band.max())


def plate_entry_height(target,xy,points,surface):
    # A thin tool can turn in the jaws. Bound its swept last body length
    # over a populated plate by its measured turning radius. Keep the site
    # ranking, IK and sampled trajectory checks independent of this estimate.
    length,width,height=target.extent_m
    if height>=width or length<=2*width:return surface
    radius=np.linalg.norm(target.points_m[:,:2]-target.center_m[:2],axis=1).max()
    axis=target.center_m[:2]-xy
    travel=np.linalg.norm(axis)
    if not travel:return surface
    axis=axis/travel
    nearby=points[points[:,2]>surface]
    delta=nearby[:,:2]-xy
    along=np.clip(delta@axis,0.,min(travel,length))
    inside=np.linalg.norm(delta-along[:,None]*axis,axis=1)<=radius
    return float(nearby[inside,2].max()) if inside.any() else surface


def _natural_paths(result,info,target,dst,dst_info,scene,model,stamp,control,start,start_rot,
                   next_obj,motion_audit,held=None,retry=False,center_hint=None,reserve=None,resolution=.005):
    from observed_collision import ObservedCollision
    from transfer_routes import refine_paths
    from collections import Counter
    collision=ObservedCollision(model.urdf,model,scene,
        scene.held_points if held else target.points_m,protected=scene.protected if held else None)
    sites=_natural_sites(dst,target,collision,center_hint)
    layout=[]
    if not held and reserve is not None and is_plate(dst.name):
        sites,layout=reserve_plate_space(sites,dst,target,collision.points,reserve,resolution,
                                          obstacle=collision,center_hint=center_hint)
    if retry and len(sites)>1:sites,layout=sites[1:],layout[1:]
    # Entry clearance protects the swept load on approach. The actual
    # landing column is the observed support under the selected footprint.
    landing=is_plate(dst.name)
    levels=[]
    for index,(_,xy,z,_) in enumerate(sites):
        turn=layout[index]['turn_rad'] if layout else 0.
        floor=landing_surface(target,xy,turn,collision.points,resolution) if landing else z
        entry=plate_entry_height(target,xy,collision.points,z) if landing else z
        levels.append((floor,entry))
    frame=info['observation_id']
    # Finger vertices in TCP coordinates at the limits of the prismatic sweep.
    fingers=[]
    for opening in (0.,1.):
        for link,pose in collision.poses(model.current,opening).items():
            if 'finger' in link and link in collision.meshes:
                vertices=collision.meshes[link][0]@pose[:3,:3].T+pose[:3,3]
                fingers.append(start_rot.inv().apply(vertices-start))
    if not fingers or not sites:
        return [],dict(reason='missing_release_geometry',sites=len(sites))
    fingers=np.vstack(fingers)
    bottom=float(target.points_m[:,2].min())
    paths=[]
    for rank,c in enumerate(result['candidates']):
        rot=(Rotation.from_quat(c['orientation_xyzw']) if c.get('orientation_xyzw') else
             Rotation.from_euler('ZY',[c['yaw_rad'],c.get('pitch_rad',0.)])*Rotation.from_matrix(model.home))
        tip=np.asarray(c['position_m'])
        offset=target.center_m-tip
        finger_low=float(rot.apply(fingers)[:,2].min())
        # Put both the lowest payload point and the opening fingers above the
        # measured scene. Keep the detector's 3 mm margin and arrival tolerance.
        low=min(bottom-tip[2],finger_low)
        def pose(p,orientation=rot):
            return dict(position_m=p.tolist(),orientation_xyzw=orientation.as_quat().tolist(),speed_scale=1.)
        for index,(_,xy,_,edge) in enumerate(sites):
            surface,entry=levels[index]
            if surface is None:continue
            turn=layout[index]['turn_rad'] if layout else 0.
            yaw=Rotation.from_euler('z',turn)
            end=yaw*rot if turn else rot
            # Preserve transport clearance. At set-down leave the 3 mm
            # collision margin plus the TCP arrival tolerance. The lower of
            # the object and the finger sweep determines the safe opening.
            gap=.003+.005+(0. if landing else MIN_ABOVE_SUPPORT_M)
            release=np.r_[xy-yaw.apply(offset)[:2],surface+gap-low]
            transit=release.copy()
            transit[2]=entry+.003+.005+MIN_ABOVE_SUPPORT_M-low+PLACE_CLEARANCE_M
            path=dict(strategy='natural',candidate_index=rank,candidate_id=c.get('candidate_id'),
                      object_id=info['object_id'],destination_id=dst_info['object_id'],observation_id=frame,
                      open_steps=3,transit=pose(transit,end),release=pose(release,end),
                      drop=dict(center_xy_m=xy.tolist(),edge_distance_m=edge,obstacle_z_m=surface,
                                bottom_z_m=float(release[2]+bottom-tip[2]),finger_z_m=float(release[2]+finger_low),
                                bottom_gap_m=float(release[2]+bottom-tip[2]-surface)))
            if layout:path['drop']['support_rank']=index
            if landing:
                path.update(plate_destination=True,place_on_support=True)
                path['drop'].update(entry_z_m=entry,support_z_m=surface)
            if held:
                path.update(resume_from=pose(start),grip_operation_id=held['grip_operation_id'],
                            start_operation_id=held['start_operation_id'])
            else:
                path.update(approach=pose(np.asarray(c['approach_m'])),contact=pose(tip),
                            inspection=pose(np.asarray(c['inspection_m'])),
                            close_steps=c.get('control',{}).get('settle_steps',3))
            paths.append(path)
    rejected=Counter()
    found=refine_paths(paths,result['candidates'],target,scene,model,stamp,control,start,start_rot,
                       next_obj,dst,motion_audit=motion_audit,obstacle=collision,rejections=rejected)
    return found,dict(strategy='natural',sites=len(sites),layout=layout,candidates=len(result['candidates']),
                      evaluated=sum(rejected.values())+len(found),rejected=dict(rejected),feasible=len(found))


def is_plate(name):
    return 'plate' in name.lower().split()


def plate_reference(store,args,dst,*,planning=False):
    """Only reuse a measured footprint with the same rim and support elevation."""
    from instance_geometry import detection
    ref=args.get('_plate_reference')
    if not ref or not is_plate(dst.name) or ref['frame']==args['before']:return
    prior,_=detection(store,ref['frame'],ref['instance'])
    tol=ref['resolution']
    a,b=prior.points_m,dst.points_m
    if abs(np.quantile(a[:,2],.1)-np.quantile(b[:,2],.1))>tol:return
    def rim(points):
        xy,r=cv2.minEnclosingCircle(points[:,:2].astype('float32'))
        return np.array(xy),r
    center,radius=rim(a)
    current,r=rim(b)
    spans_rim=(np.all(b[:,:2].min(0)<=a[:,:2].min(0)+tol)
               and np.all(b[:,:2].max(0)>=a[:,:2].max(0)-tol))
    # A utensil can cover an extremum without moving the plate. Require
    # measured rim points on opposing sides in both axes, not just a circle fit.
    delta=b[:,:2]-center
    edge=delta[abs(np.linalg.norm(delta,axis=1)-radius)<=tol]
    sectors=np.argmax(np.column_stack((edge,-edge)),axis=1)
    surrounded=len(np.unique(sectors))==4
    if (spans_rim or (not planning and surrounded)) and abs(radius-r)<=tol and np.linalg.norm(center-current)<=tol:
        # Leave the normal measured aim intact when the full rim is visible.
        return None if planning else a
    if planning and not spans_rim and r<=radius+tol and abs(np.linalg.norm(b[:,:2]-center,axis=1).max()-radius)<=tol:
        # A matching partial rim can guide aim, never authorize opening.
        return center


def area_admitted(inside,total,threshold):
    if not 0 < threshold <= 1 or not 0 <= inside <= total or not total:
        raise ValueError('invalid_plate_coverage')
    # Compare integer areas, without a tolerance band below the configured fraction.
    from fractions import Fraction
    return Fraction(int(inside),int(total)) >= Fraction(str(threshold))


def plate_projection(plate,body,threshold,*,resting=False,correction=True,drop_point=None):
    """Project measured surfaces onto the fitted inner floor. Each cell counts once."""
    from scipy.spatial import cKDTree
    if (len(plate)<24 or not np.isfinite(plate).all() or (body is None and drop_point is None)
            or (body is not None and (len(body)<24 or not np.isfinite(body).all()))):
        raise ValueError('missing_plate_geometry')
    xy=plate[:,:2]
    span=np.ptp(xy,axis=0)
    center=xy.min(axis=0)+span/2
    # Seed on the inner flat patch, excluding the elevated annulus and side walls.
    inner=np.linalg.norm(xy-center,axis=1)<min(span)*.2
    if inner.sum()<24:raise ValueError('missing_inner_surface')
    pitch=float(np.median(cKDTree(xy).query(xy,k=2)[0][:,1]))
    if not 0<pitch<MIN_ABOVE_SUPPORT_M:raise ValueError('unresolved_plate_surface')
    z=plate[:,2]
    seed=inner & (abs(z-np.median(z[inner]))<=pitch)
    design=np.column_stack((xy-center,np.ones(len(xy))))
    fit,_,rank,_=np.linalg.lstsq(design[seed],z[seed],rcond=None)
    if rank!=3 or seed.sum()<24:raise ValueError('missing_inner_surface')
    n=np.r_[-fit[:2],1.]
    n/=np.linalg.norm(n)
    origin=np.r_[center,fit[2]]
    u=np.cross([0.,1.,0.],n)
    u/=np.linalg.norm(u)
    axes=np.column_stack((u,np.cross(n,u)))
    # Only measured near-planar points can qualify for the contact exception.
    flat=abs((plate-origin)@n)<=pitch
    cell=max(.001,pitch)
    def pixels(points):
        return np.rint((points-origin)@axes/cell).astype(int)
    a=pixels(plate[flat])
    b=pixels(body) if body is not None else a
    base=np.minimum(a.min(0),b.min(0))-3
    size=np.maximum(a.max(0),b.max(0))-base+4
    if max(size)>2048:raise ValueError('invalid_projection_extent')
    def raster(coords):
        im=np.zeros(tuple(size),np.uint8)
        im[tuple((coords-base).T)]=1
        return cv2.morphologyEx(im,cv2.MORPH_CLOSE,np.ones((3,3),np.uint8))
    floor=raster(a)
    # Never fill a rectangle or the convex hull of missing / non-planar regions.
    _,labels=cv2.connectedComponents(floor)
    seeds=pixels(plate[seed & flat])
    if not len(seeds):raise ValueError('missing_inner_surface')
    label=int(np.bincount(labels[tuple((seeds-base).T)])[1:].argmax()+1)
    valid=labels==label
    if valid.sum()<24:raise ValueError('missing_inner_surface')
    flat[flat]=valid[tuple((a-base).T)]
    if resting:
        # A resting object covers its own support. Only infer enclosed holes
        # after support_surface has fitted the surrounding measured floor.
        exterior=valid.astype(np.uint8)
        cv2.floodFill(exterior,None,(0,0),2)
        valid=exterior!=2
    meta={}
    if drop_point is not None:
        # A measured release location is independent of payload area.
        tip=np.asarray(drop_point,dtype=float)
        if tip.shape!=(3,) or not np.isfinite(tip).all():raise ValueError('invalid_drop_point')
        index=pixels(tip[None,:])[0]-base
        on_floor=np.all(index>=0) and np.all(index<size) and valid[tuple(index)]
        if not on_floor:
            # Test the same half-cell footprint at the measured sample,
            # avoiding double rounding across a grid boundary. Only the
            # connected inner floor contributes, never a rim or a hull.
            d=np.linalg.norm((plate[flat]-tip)@axes,axis=1)
            on_floor=d.min()<cell/2
        meta['tcp_over_plate']=bool((tip-origin)@n>0 and on_floor)
    if body is None:
        return dict(meta,overlap=None,area_ok=None),plate[flat],None
    obj=np.argwhere(raster(b))+base
    def count(shift):
        idx=obj+shift-base
        idx=idx[np.all((idx>=0)&(idx<size),axis=1)]
        return int(valid[tuple(idx.T)].sum())
    k=count(np.zeros(2,int))
    ok=area_admitted(k,len(obj),threshold)
    meta.update(overlap=k/len(obj),threshold=threshold,area_ok=ok,cell_m=cell,
              object_area_m2=len(obj)*cell**2,overlap_area_m2=k*cell**2,
              plate_area_m2=int(valid.sum())*cell**2,surface_points=int(flat.sum()),
              plane_origin_m=origin.tolist(),normal=n.tolist(),surface_band_m=pitch,
              bottom_gap_m=float(((body-origin)@n).min()))
    # One displacement towards the measured centre. Sweep cells in memory, no IK search.
    offset=np.zeros(3)
    if correction and not ok:
        goal=np.argwhere(valid).mean(0)+base-obj.mean(0)
        steps=max(1,math.ceil(np.linalg.norm(goal)))
        for i in range(1,steps+1):
            shift=np.rint(goal*i/steps).astype(int)
            if area_admitted(count(shift),len(obj),threshold):
                offset=axes@shift*cell
                break
    return meta,plate[flat],offset


class _PlateContact:
    """Only identical destination floor returns may touch the underside."""
    def __init__(self,points):
        from scipy.spatial import cKDTree
        self.tree=cKDTree(points)

    def query(self,points):
        distance,index=self.tree.query(points)
        return np.where(distance<1.e-7,0.,np.inf),index


def _plate_action(check,shift,prior):
    if check['bottom_gap_m'] < -check['surface_band_m']:
        return 'below_support'
    if not check['area_ok']:
        if 'adjust' in prior or 'descend' in prior or not np.any(shift):
            return 'outside_release_area'
        return 'adjust'
    # Reuse the natural path's 3 mm clearance, 5 mm arrival tolerance and
    # support separation. The lower of finger and payload determines TCP height.
    if check['clearance_m']>check['safe_gap_m']+.005:
        if 'descend' in prior:return 'release_height_unreached'
        return 'descend'
    return 'open'


def _plate_plan(held,info,target,dst,dst_info,scene,model,stamp,start,rot):
    """Historical path diagnostic only. Never used for live plate admission."""
    from observed_collision import ObservedCollision
    from transfer_routes import refine_paths
    from collections import Counter
    check,floor,shift=plate_projection(dst.points_m,target.points_m,held.get('plate_overlap',.8))
    normal=np.array(check['normal'])
    origin=np.array(check['plane_origin_m'])
    collision=ObservedCollision(model.urdf,model,scene,scene.held_points,protected=scene.protected)
    # Overlapping masks never grant the exception for another object.
    foreign=scene.plate_conflicts
    if len(foreign):
        from instance_geometry import _point_keys
        floor=floor[~np.isin(_point_keys(floor),_point_keys(foreign))]
    finger=[]
    for opening in (0.,1.):
        for name,pose in collision.poses(model.current,opening).items():
            if 'finger' in name and name in collision.meshes:
                vertices=collision.meshes[name][0]@pose[:3,:3].T+pose[:3,3]
                finger.append(float(((vertices-origin)@normal).min()))
    if not finger or not len(floor):raise ValueError('missing_release_geometry')
    gap=min(check['bottom_gap_m'],min(finger))
    safe=.003+.005+MIN_ABOVE_SUPPORT_M
    check.update(clearance_m=gap,safe_gap_m=safe,tcp_height_m=float((start-origin)@normal),
                 finger_gap_m=min(finger),support_points=len(floor))
    action=_plate_action(check,shift,held.get('plate_moves',[]))
    check.update(action=action,payload=scene.payload_stats)
    def reject(reason):
        return dict(status='UNKNOWN',reason=reason,plate_check=check)
    if action not in ('open','adjust','descend'):return reject(action)
    end=start.copy()
    if action=='adjust':end+=shift
    if action=='descend':end-=normal*(gap-safe)
    limits=stamp['proprioception']
    def pose(p):
        if np.any(p<limits['workspace_min_m']) or np.any(p>limits['workspace_max_m']):
            raise ValueError('outside_workspace')
        return dict(position_m=p.tolist(),orientation_xyzw=rot.as_quat().tolist(),speed_scale=1.)
    retreat=end+normal*PLACE_CLEARANCE_M
    if not all(interpolation_fits(p,q,rot.as_quat(),rot.as_quat(),1.,limits['control_cost'])
               for p,q in ((start,end),(end,retreat))):
        return reject('interpolation_limit')
    path=dict(strategy='natural',plate_destination=True,plate_action=action,plate_check=check,
              candidate_index=0,candidate_id=held['candidate_id'],object_id=info['object_id'],
              destination_id=dst_info['object_id'],observation_id=info['observation_id'],
              grip_operation_id=held['grip_operation_id'],start_operation_id=held['start_operation_id'],
              resume_from=pose(start),transit=pose(end),release=pose(end),retreat=pose(retreat),open_steps=3)
    reasons=Counter()
    # A planar correction authorizes just that motion. Only a new measured
    # exposure at its endpoint can authorize a descent or a release.
    stage='transit' if action=='adjust' else 'release'
    found=refine_paths([path],[{}],target,scene,model,stamp,limits['control_cost'],start,rot,None,dst,
                       obstacle=collision,rejections=reasons,fixed_from=stage,
                       plate_support=_PlateContact(floor) if check['area_ok'] else None)
    if not found:return reject(next(iter(reasons),'path_not_feasible'))
    plan=found[0]
    if action=='adjust':
        plan.pop('opening_samples',None)
        plan.pop('retreat')
        plan.pop('release')
    return dict(status='PASS',reason='plate_'+action,operation_plan=plan,plate_check=check,
                observation_id=info['observation_id'],object_id=info['object_id'],instance_id=info['instance_id'])


def immediate_plate(held,target,dst,scene,reference=None):
    """One measured footprint, no commanded pose or motion feasibility prediction."""
    sample=held['payload']
    if not sample or scene.payload_stats['grip']!=held['grip_operation_id']:
        raise ValueError('payload_binding_mismatch')
    check,_,_=plate_projection(dst.points_m,target.points_m,held.get('plate_overlap',.8),correction=False)
    if not check['area_ok'] and reference is not None:
        prior,_,_=plate_projection(reference,target.points_m,check['threshold'],correction=False)
        if prior['area_ok']:
            check=dict(prior,visible_overlap=check['overlap'],surface_source='registered_plate')
    # At a checked transit the original pickup may only match one way:
    # the visible part fits it, but the old tips no longer fit current depth.
    # Never trim collision geometry or use this for a missed waypoint.
    reached=held.get('reached_transit')
    if (not check['area_ok'] and reached and getattr(scene,'pickup_residual',0.)>2*sample['error_m']):
        recent=target.points_m[:scene.recent_count]
        for floor,label in ((dst.points_m,'live_plate'),(reference,'registered_plate')):
            if floor is None:continue
            seen,_,_=plate_projection(floor,recent,check['threshold'],drop_point=reached['tcp'],correction=False)
            if seen['tcp_over_plate'] and seen['area_ok']:
                return dict(status='PASS',reason='reached_transit_over_plate',
                            plate_check=dict(check,basis='measured_transit',surface_source=label,
                                tcp_over_plate=True,visible_target_overlap=seen['overlap'],
                                pickup_residual_m=scene.pickup_residual,action='open',payload=scene.payload_stats))
    check.update(payload=scene.payload_stats,action='open' if check['area_ok'] else 'hold')
    if not check['area_ok']:
        return dict(status='UNKNOWN',reason='outside_release_area',plate_check=check)
    return dict(status='PASS',reason='plate_open',plate_check=check)


def remaining_plan(args,info,target,dst,dst_info,scene,model,stamp):
    """One already verified load, at the actual measured TCP. No pickup prefix."""
    held=args['_held']
    if is_plate(dst.name) and not held.get('replan_transport'):return immediate_plate(held,target,dst,scene)
    t=stamp['proprioception']
    flange=np.asarray(t['flange_pose_base'])
    start=flange[:3,3]+flange[:3,:3]@model.tip_offset
    rot=Rotation.from_matrix(flange[:3,:3])
    if info['object_id']==dst_info['object_id']:raise ValueError('destination_is_payload')
    # The same measured, grip-bound geometry as the fixed-path check.
    if scene.payload_stats['grip']!=held['grip_operation_id']:raise ValueError('payload_binding_mismatch')
    c=dict(candidate_id=held['candidate_id'],position_m=start.tolist(),orientation_xyzw=rot.as_quat().tolist())
    paths,search=_natural_paths(dict(candidates=[c]),info,target,dst,dst_info,scene,model,stamp,
        t['control_cost'],start,rot,None,None,held)
    search['payload']=scene.payload_stats
    if not paths:
        return dict(status='UNKNOWN',reason='no_checked_remaining_path',placement_search=search)
    path=paths[0]
    return dict(status='PASS',reason='checked_remaining_path',operation_plan=path,placement_search=search,
                approach_m=path['transit']['position_m'],release_m=path['release']['position_m'],
                retreat_m=path['retreat']['position_m'],orientation_xyzw=c['orientation_xyzw'],
                object_id=info['object_id'],instance_id=info['instance_id'],observation_id=info['observation_id'])


def complete_plans(store,args,info,target,scene,model,stamp,result,*,expanded=False,motion_audit=None):
    from instance_geometry import detection
    if not result.get("candidates") or not args.get("destination_id"):
        return result
    frame=args["before"]
    if args["instance_id"]==args["destination_id"]:
        raise ValueError("destination_is_payload")
    dst,dst_info=detection(store,frame,args["destination_id"])
    if dst_info.get("object_id")==info.get("object_id"):
        raise ValueError("destination_is_payload")
    next_obj=detection(store,frame,args["next_instance_id"])[0] if args.get("next_instance_id") else None
    telemetry=stamp["proprioception"]
    control=telemetry.get("control_cost",{"max_step_m":.04})
    flange=np.asarray(telemetry["flange_pose_base"])
    start=flange[:3,3]+flange[:3,:3]@np.asarray(telemetry["flange_tip_offset"])
    start_rot=Rotation.from_matrix(flange[:3,:3])
    if args.get("release_strategy","natural")=="natural":
        from instance_geometry import pickup_body
        target=pickup_body(target,info)
        hint=plate_reference(store,args,dst,planning=True)
        recent=(args.get('_plate_reference') or {}).get('recent')
        if (hint is not None and recent and cv2.pointPolygonTest(
                cv2.convexHull(dst.points_m[:,:2].astype('float32')),tuple(hint),False)<0):
            # The centre itself is invisible. Add the last unobstructed
            # column to the live collision scene, never erase live depth.
            from rgbd_evidence import load_frame
            from copy import copy
            old,_=detection(store,recent['frame'],recent['instance'])
            hull=cv2.convexHull(old.points_m[:,:2].astype('float32'))
            if cv2.pointPolygonTest(hull,tuple(hint),False)>0:
                _,depth=load_frame(store/recent['frame'])
                xy,r=cv2.minEnclosingCircle(hull)
                pts=depth.reshape(-1,3)
                keep=np.isfinite(pts).all(1)&(np.linalg.norm(pts[:,:2]-xy,axis=1)<=r)
                scene=copy(scene)
                scene.points=np.vstack([scene.points,pts[keep]])
        ref=args.get('_plate_reference') or {}
        reserve=[]
        for iid in ref.get('reserve',[]):
            try:other,meta=detection(store,frame,iid)
            except (OSError,ValueError,KeyError):continue
            if (meta['observation_id']==frame and meta['step']==info['step']
                    and other.center_m[2]<dst.top_m+other.extent_m[2]
                    and np.linalg.norm(other.center_m[:2]-dst.center_m[:2])>max(dst.extent_m[:2])/2):
                reserve.append(other)
        paths,search=_natural_paths(result,info,target,dst,dst_info,scene,model,stamp,control,
                                    start,start_rot,next_obj,motion_audit,retry=args.get('retry_release',False),
                                    center_hint=hint,reserve=reserve if "reserve" in ref else None,
                                    resolution=ref.get('resolution',.005))
        if not paths:
            return dict(status="UNKNOWN",reason="no_feasible_observed_transfer",observation_id=frame,
                        instance_id=info["instance_id"],candidates=[],placement_search=search,
                        rejected_stages=search.get('rejected') or {'missing_release_geometry':1})
        result['placement_search']=search
        return _select(paths,result,args,control,start_rot,'robustness' in result['candidates'][0],target)
    hull=cv2.convexHull(dst.points_m[:,:2].astype("float32"))
    # Sample measured destination cells and require support under the payload's visible footprint.
    footprint=target.points_m[::max(1,len(target.points_m)//70),:2]-target.center_m[:2]
    sites=np.vstack((dst.center_m[:2],dst.points_m[::max(1,len(dst.points_m)//36),:2]))
    guarded='robustness' in result["candidates"][0]
    if guarded:
        # A sparse surface sample can miss the narrow feasible band for long payloads.
        # Search the inner portion in both dimensions. Every trial still needs measured support.
        grid=np.linspace(-.32,.32,15) if expanded else np.linspace(-.18,.18,7)
        inner=np.stack(np.meshgrid(grid,grid),axis=-1).reshape(-1,2)
        sites=np.vstack((sites,dst.center_m[:2]+inner*np.ptp(dst.points_m[:,:2],axis=0)))
    surface=measured_support(sites,max(.008,.35*min(target.extent_m[:2])),dst.points_m,scene)
    order=np.argsort(np.where(np.isfinite(surface),surface+0.025*np.linalg.norm(sites-dst.center_m[:2],axis=1),np.inf))
    from collections import Counter
    rejected=Counter()
    rejected['unconfirmed_destination_surface']=int((~np.isfinite(surface)).sum())
    paths=[]
    ik_cache={}
    def feasible(pos,rot):
        key=tuple(np.round(np.r_[pos,rot.as_quat()],5))
        if key not in ik_cache:
            ik_cache[key]=model.solve_rotation(pos,rot.as_matrix())["status"]=="FEASIBLE"
        return ik_cache[key]
    footprints={}
    if expanded:
        # A cheap release veto before solving full transfer paths. A previously
        # placed object may occupy the first support sites in the normal search.
        from observed_collision import ObservedCollision
        from scipy.spatial import cKDTree
        obstacle=ObservedCollision(model.urdf,model,scene,target.points_m)
        support_tree=cKDTree(dst.points_m)
        basis=Rotation.from_euler('z',target.yaw_rad).as_matrix()
        local=(target.points_m-target.center_m)@basis
        bounds=local.min(axis=0),local.max(axis=0)
        clear_at_release={}
        release_checks={}

    for rank,c in enumerate(result["candidates"]):
        if c.get("orientation_xyzw"):
            rot=Rotation.from_quat(c["orientation_xyzw"])
        else:
            rot=Rotation.from_matrix(Rotation.from_euler("ZY",[c["yaw_rad"],c.get("pitch_rad",0)]).as_matrix()@model.home)
        tip=np.asarray(c["position_m"]); app=np.asarray(c["approach_m"]); lift=np.asarray(c["inspection_m"])
        offset=target.center_m-tip
        radius=max(PLACE_CLEARANCE_M,.5*np.linalg.norm(target.extent_m[:2]))
        angle=math.remainder(dst.yaw_rad-target.yaw_rad,math.pi)
        modes=[0.] if abs(angle)<.10 else [0.,angle]
        if expanded:
            modes=list(dict.fromkeys([0.,angle,math.remainder(angle+math.pi/2,math.pi),math.pi/4,-math.pi/4]))
        best=None
        for turn in modes:
            rz=Rotation.from_euler("z",turn);release_rot=rz*rot
            foot=footprint@rz.as_matrix()[:2,:2].T
            considered=0
            for i in order:
                if not np.isfinite(surface[i]):continue
                xy=sites[i]
                if (turn,i) not in footprints:
                    footprints[turn,i]=np.mean([cv2.pointPolygonTest(hull,tuple(pt),False)>=0 for pt in xy+foot])
                if footprints[turn,i]<.9:
                    rejected['support']+=1;continue
                center=np.r_[xy,surface[i]+.5*target.extent_m[2]+MIN_ABOVE_SUPPORT_M]
                if expanded:
                    if (turn,i) not in clear_at_release:
                        clear_at_release[turn,i]=obstacle.payload_clear(center,rz.as_matrix()@basis,bounds,.003,support_tree)
                    if not clear_at_release[turn,i]:
                        rejected['release_obstruction']+=1
                        continue
                considered+=1
                if considered>(2 if expanded else 4):break
                release=center-rz.apply(offset)
                if expanded:
                    # The same destination footprint has different wrist clearance
                    # for different contacts. Check each contact before accepting the site.
                    key=tuple(np.r_[release,release_rot.as_quat()])
                    if key not in release_checks:
                        q=model.solve_rotation(release,release_rot.as_matrix())
                        release_checks[key]=q['status']=='FEASIBLE' and obstacle.arm_clear(q['joints_rad'],0.)
                    if not release_checks[key]:
                        rejected['release_arm_or_ik']+=1
                        continue
                n=max(3,int(np.ceil(np.linalg.norm(xy-target.center_m[:2])/radius))+1)
                corridor=scene.column_top(np.linspace(target.center_m[:2],xy,n),radius,np.nan)
                if not np.isfinite(corridor).all():
                    rejected['depth']+=1;continue
                clearance=max(lift[2],release[2]+.04,float(max(corridor))+max(abs(offset[2]),.5*target.extent_m[2])+PLACE_CLEARANCE_M)
                transit=np.r_[release[:2],clearance]
                # The payload may travel diagonally upward. Check the lower envelope along that segment.
                line=np.linspace(lift[2],clearance,n)
                rise=np.any(line-np.maximum(0,-offset[2])-.5*target.extent_m[2]<corridor+MIN_ABOVE_SUPPORT_M)
                clear=np.r_[lift[:2],clearance] if rise else lift
                # For the sampled planner, clearance and transit are search seeds, not commands.
                # A high seed can be unreachable even though a shorter checked path exists.
                if not guarded and rise and not feasible(clear,rot):
                    rejected['pickup_clearance_ik']+=1;continue
                # An unloaded vertical retreat follows a prefix of the vertical insertion path.
                retreat=release.copy()
                retreat[2]=min(transit[2],release[2]+max(.025,float(target.extent_m[2])+.010))
                if not all(feasible(p,release_rot) for p in np.linspace(release,retreat,4)):continue
                if not guarded and not all(feasible(p,r) for p,r in ((transit,release_rot),(release,release_rot),
                            ((clear+transit)/2,Rotation.from_rotvec(.5*(release_rot*rot.inv()).as_rotvec())*rot))):
                    rejected['transfer_ik']+=1;continue
                stages=(("approach",app,rot),("contact",tip,rot),("inspection",lift,rot),
                        *((("clearance",clear,rot),) if rise else ()),("transit",transit,release_rot),
                        ("release",release,release_rot),("retreat",retreat,release_rot))
                if c.get('approach_via'):
                    via=c['approach_via']
                    stages=(('approach_via',np.asarray(via['position_m']),Rotation.from_quat(via['orientation_xyzw'])),*stages)
                grip_steps=c.get("control",{}).get("settle_steps",3)
                pos,quat=start,start_rot.as_quat()
                path={}
                for name,p,r in stages:
                    rate=1.
                    q=r.as_quat()
                    if not interpolation_fits(pos,p,quat,q,rate,control):break
                    path[name]=dict(position_m=p.tolist(),orientation_xyzw=q.tolist(),speed_scale=rate)
                    pos,quat=p,q
                if len(path)!=len(stages):
                    rejected["interpolation_limit"]+=1;continue
                # Same contact, same rank. Preserve the existing surface and yaw order.
                best=dict(**path,close_steps=grip_steps,open_steps=3,candidate_index=rank,
                          candidate_id=c.get("candidate_id"),object_id=info["object_id"],
                          destination_id=dst_info["object_id"],observation_id=frame)
                break
            if best:break
        if best:paths.append(best)
    from transfer_routes import refine_paths
    paths=refine_paths(paths,result["candidates"],target,scene,model,stamp,control,start,start_rot,next_obj,dst,motion_audit=motion_audit)
    if result.get('candidates') and 'robustness' in result['candidates'][0]:
        paths=[p for p in paths if p['trajectory_check']=='sampled_urdf_depth']
    if not paths:
        if guarded and not expanded:
            widened=complete_plans(store,args,info,target,scene,model,stamp,result,expanded=True,motion_audit=motion_audit)
            widened['placement_search']=dict(mode='alternate_sites_and_yaws',first_pass=dict(rejected))
            return widened
        return dict(status="UNKNOWN",reason="no_feasible_observed_transfer",observation_id=frame,
                    instance_id=info["instance_id"],candidates=[],rejected_stages=dict(rejected))
    return _select(paths,result,args,control,start_rot,guarded)


def prefer_upright_plate(paths,candidates):
    """Break near ties among already checked plate transfers using jaw tilt.

    Limit the choice to the contact quality variation measured for the best
    grasp itself. Never add candidates or change the model's contact scores.
    """
    if len(paths)<2 or not paths[0].get('plate_destination'):return paths
    first=candidates[paths[0]['candidate_index']]
    spread=(first.get('robustness') or {}).get('quality_samples',[])
    if not spread or 'approach_direction' not in first:return paths
    low=first['reliability_score']-float(np.std(spread))
    best=0
    for i,p in enumerate(paths[1:],1):
        c=candidates[p['candidate_index']]
        if c.get('reliability_score',0)<low or not c.get('approach_direction'):continue
        if c['approach_direction'][2]<candidates[paths[best]['candidate_index']]['approach_direction'][2]:
            best=i
    return [paths[best],*paths[:best],*paths[best+1:]]


def balanced_plate_contact(paths,candidates,target):
    # Flat, long items can pivot at an end grip during the lift. Break
    # near ties inside the existing checked shortlist, within the same
    # measured quality spread as the upright preference.
    if target is None or len(paths)<2 or not paths[0].get('plate_destination'):return
    length,width,height=target.extent_m
    if height>=width or length<=2*width:return
    best=candidates[paths[0]['candidate_index']]
    spread=(best.get('robustness') or {}).get('quality_samples')
    if not spread:return
    low=best['reliability_score']-float(np.std(spread))
    def lever(path):
        if candidates[path['candidate_index']]['reliability_score']<low:return math.inf
        return math.dist(path['contact']['position_m'][:2],target.center_m[:2])
    if lever(paths[0])>width:
        i=min(range(len(paths)),key=lambda k:lever(paths[k]))
        paths.insert(0,paths.pop(i))


def _select(paths,result,args,control,start_rot,guarded,target=None):
    paths.sort(key=lambda p:contact_rank_key(result['candidates'][p['candidate_index']]))
    if guarded:
        paths=prefer_short_turn(paths,lambda p:result['candidates'][p['candidate_index']],start_rot)
        paths=paths[:args.get("top_k",3)]
        paths=prefer_upright_plate(paths,result['candidates'])
        balanced_plate_contact(paths,result['candidates'],target)
        paths.sort(key=lambda path:path.get('_extended_exit',False))
        if paths and 'support_rank' in paths[0].get('drop',{}):
            # Only trade comparable contacts for better supported placements.
            first=result['candidates'][paths[0]['candidate_index']]
            sample=(first.get('robustness') or {}).get('quality_samples') or []
            low=first['reliability_score']-(float(np.std(sample)) if sample else 0.)
            eligible=[i for i,p in enumerate(paths)
                      if p.get('_extended_exit')==paths[0].get('_extended_exit')
                      and result['candidates'][p['candidate_index']]['reliability_score']>=low]
            best=min(eligible,key=lambda i:paths[i]['drop']['support_rank'])
            paths.insert(0,paths.pop(best))
    for path in paths:path.pop('_extended_exit',None)
    for path in paths:
        path["source_rank"]=path["candidate_index"]
        options=[]
        for alternate in paths:
            if path is alternate:continue
            first=path["contact"];second=alternate["contact"]
            distance=math.dist(first["position_m"],second["position_m"])
            angle=2*math.acos(min(1.,abs(np.dot(first["orientation_xyzw"],second["orientation_xyzw"]))))
            min_depth=max(result["candidates"][p["candidate_index"]].get("depth_resolution_m",.005)
                          for p in (path,alternate))
            if distance<.005 and abs(first["position_m"][2]-second["position_m"][2])<min_depth and angle<.22:continue
            origin=path["inspection"];approach=alternate["approach"]
            if interpolation_fits(origin["position_m"],approach["position_m"],origin["orientation_xyzw"],
                                  approach["orientation_xyzw"],approach["speed_scale"],control):
                options.append(dict(source_rank=alternate["candidate_index"]))
        path["switch_options"]=options[:2]
    chosen=paths[0]
    for path in paths:
        path["effect_requirements"]={"payload_held":{"after":["contact","close","inspection"],
            "evidence":"current post-inspection observation and original target instance",
            "gates":["clearance","transit","release"]}}
    ordered=[result["candidates"][p["source_rank"]] for p in paths]
    for index,path in enumerate(paths):path["candidate_index"]=index
    alternatives=paths[1:] if guarded else [next(p for p in paths if p["source_rank"]==alt["source_rank"]) for alt in chosen["switch_options"]]
    return result | ordered[0] | dict(candidates=ordered,operation_plan=chosen,alternatives=alternatives,
                 recovery_operation=args.get("_feedback_operation"),feasibility=chosen["trajectory_check"])


def contact_rank_key(candidate):
    """Rank only by contact reliability, engagement, model confidence and identity."""
    return (-candidate.get('reliability_score',0.), -candidate.get('E',0.),
            -(candidate.get('model_confidence') or 0.), candidate.get('candidate_id') or '')

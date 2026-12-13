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


def _natural_sites(dst, target, obstacle):
    """Five interior drop centres. Rank by edge clearance and observed relief."""
    hull=cv2.convexHull(dst.points_m[:,:2].astype('float32'))
    moments=cv2.moments(hull)
    if not moments['m00']:return []
    mid=np.array([moments['m10'],moments['m01']])/moments['m00']
    radius=cv2.pointPolygonTest(hull,tuple(mid),True)
    if radius<=0:return []
    basis=Rotation.from_euler('z',target.yaw_rad).as_matrix()[:2,:2]
    footprint=(target.points_m[:,:2]-target.center_m[:2])@basis
    lo,hi=footprint.min(axis=0),footprint.max(axis=0)
    sites=[]
    for direction in ([0,0],[1,0],[-1,0],[0,1],[0,-1]):
        xy=mid+.36*radius*np.asarray(direction)
        edge=cv2.pointPolygonTest(hull,tuple(xy),True)
        if edge<=0:continue
        # Use the full observed payload box, including overhang. An occupied
        # destination raises the release floor instead of invalidating the site.
        uv=(obstacle.points[:,:2]-xy)@basis
        mask=np.all((uv>=lo-.005)&(uv<=hi+.005),axis=1)
        if not mask.any():continue
        z=max(float(dst.top_m),float(obstacle.points[mask,2].max()))
        sites.append((z-edge,xy,z,edge))
    return sorted(sites,key=lambda v:v[0])


def _natural_paths(result,info,target,dst,dst_info,scene,model,stamp,control,start,start_rot,
                   next_obj,motion_audit,held=None,retry=False):
    from observed_collision import ObservedCollision
    from transfer_routes import refine_paths
    from collections import Counter
    collision=ObservedCollision(model.urdf,model,scene,
        scene.held_points if held else target.points_m,protected=scene.protected if held else None)
    sites=_natural_sites(dst,target,collision)
    if retry and len(sites)>1:sites=sites[1:]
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
        def pose(p):
            return dict(position_m=p.tolist(),orientation_xyzw=rot.as_quat().tolist(),speed_scale=1.)
        for _,xy,surface,edge in sites:
            release=np.r_[xy-offset[:2],surface+.003+.005+MIN_ABOVE_SUPPORT_M-low]
            transit=release.copy()
            transit[2]+=PLACE_CLEARANCE_M
            path=dict(strategy='natural',candidate_index=rank,candidate_id=c.get('candidate_id'),
                      object_id=info['object_id'],destination_id=dst_info['object_id'],observation_id=frame,
                      open_steps=3,transit=pose(transit),release=pose(release),
                      drop=dict(center_xy_m=xy.tolist(),edge_distance_m=edge,obstacle_z_m=surface,
                                bottom_z_m=float(release[2]+bottom-tip[2]),finger_z_m=float(release[2]+finger_low),
                                bottom_gap_m=float(release[2]+bottom-tip[2]-surface)))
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
    return found,dict(strategy='natural',sites=len(sites),candidates=len(result['candidates']),
                      evaluated=sum(rejected.values())+len(found),rejected=dict(rejected),feasible=len(found))


def remaining_plan(args,info,target,dst,dst_info,scene,model,stamp,original):
    """One already verified load, at the actual measured TCP. No pickup prefix."""
    held=args['_held']
    t=stamp['proprioception']
    flange=np.asarray(t['flange_pose_base'])
    start=flange[:3,3]+flange[:3,:3]@model.tip_offset
    rot=Rotation.from_matrix(flange[:3,:3])
    if info['object_id']==dst_info['object_id']:raise ValueError('destination_is_payload')
    # The bound contact observation describes the carried body, even when
    # the live mask now includes distant table returns. Transform the entire
    # original cloud with measured poses, retaining unassociated scene points.
    from dataclasses import replace
    contact=held['contact']
    change=rot*Rotation.from_quat(contact['orientation_xyzw']).inv()
    def attached(points):
        return start+change.apply(points-np.asarray(contact['position_m']))
    body=attached(original.points_m)
    center=attached(original.center_m)
    axis=change.apply([math.cos(original.yaw_rad),math.sin(original.yaw_rad),0.])
    target=replace(original,points_m=body,center_m=center,yaw_rad=math.atan2(axis[1],axis[0]),
                   top_m=float(body[:,2].max()))
    # A stray return in the live mask outside the carried box remains an obstacle.
    basis=Rotation.from_euler('z',target.yaw_rad).as_matrix()
    box=(body-center)@basis
    local=(scene.held_points-center)@basis
    scene.held_points=scene.held_points[np.all((local>=box.min(0)-.003)&(local<=box.max(0)+.003),axis=1)]
    if not len(scene.held_points):raise ValueError('no_observed_payload_at_bound_pose')
    c=dict(candidate_id=held['candidate_id'],position_m=start.tolist(),orientation_xyzw=rot.as_quat().tolist())
    paths,search=_natural_paths(dict(candidates=[c]),info,target,dst,dst_info,scene,model,stamp,
        t['control_cost'],start,rot,None,None,held)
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
        paths,search=_natural_paths(result,info,target,dst,dst_info,scene,model,stamp,control,
                                    start,start_rot,next_obj,motion_audit,retry=args.get('retry_release',False))
        if not paths:
            return dict(status="UNKNOWN",reason="no_feasible_observed_transfer",observation_id=frame,
                        instance_id=info["instance_id"],candidates=[],placement_search=search,
                        rejected_stages=search.get('rejected') or {'missing_release_geometry':1})
        result['placement_search']=search
        return _select(paths,result,args,control,start_rot,'robustness' in result['candidates'][0])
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


def _select(paths,result,args,control,start_rot,guarded):
    paths.sort(key=lambda p:contact_rank_key(result['candidates'][p['candidate_index']]))
    if guarded:
        paths=prefer_short_turn(paths,lambda p:result['candidates'][p['candidate_index']],start_rot)
        paths=paths[:args.get("top_k",3)]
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

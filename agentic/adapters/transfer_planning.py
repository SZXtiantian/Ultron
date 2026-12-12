"""Bounded complete-operation search on observed surfaces. Never issues an actuator command."""
import math
import cv2
import numpy as np
from scipy.spatial.transform import Rotation
from control_cost import move_steps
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


def complete_plans(store,args,info,target,scene,model,stamp,result,*,expanded=False):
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
    control=telemetry.get("control_cost",{"max_step_m":.04,"settle_estimate":2,"remaining_steps":None})
    flange=np.asarray(telemetry["flange_pose_base"])
    start=flange[:3,3]+flange[:3,:3]@np.asarray(telemetry["flange_tip_offset"])
    start_rot=Rotation.from_matrix(flange[:3,:3])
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
        speed=min(.55,max(.3,c.get("control",{}).get("speed_scale",.4)))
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
                    # for different contacts. Do not prune all but the cheapest before IK.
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
                stages=(("approach",app,rot,.8),("contact",tip,rot,speed),("inspection",lift,rot,speed),
                        *((("clearance",clear,rot,.65),) if rise else ()),("transit",transit,release_rot,.65),("release",release,release_rot,.4),
                        ("retreat",retreat,release_rot,.8))
                grip_steps=c.get("control",{}).get("settle_steps",7)
                pos,quat=start,start_rot.as_quat()
                path={};cost=grip_steps+7
                for name,p,r,rate in stages:
                    q=r.as_quat();steps,reachable=move_steps(pos,p,quat,q,rate,control)
                    if not reachable:break
                    path[name]=dict(position_m=p.tolist(),orientation_xyzw=q.tolist(),speed_scale=rate,estimated_steps=steps)
                    cost+=steps;pos,quat=p,q
                if len(path)!=len(stages):
                    rejected["interpolation_limit"]+=1;continue
                next_cost=0
                if next_obj is not None:
                    next_cost=move_steps(pos,next_obj.center_m+[0,0,.075],quat,quat,.8,control)[0]
                jaw=c.get("jaw_support",{})
                counts=[jaw.get("negative_side_points",0),jaw.get("positive_side_points",0)]
                imbalance=1-min(counts)/max(1,max(counts)) if any(counts) else 0.
                # Geometric contact and original candidate order are preferences, not probabilities.
                value=cost+next_cost
                item=dict(**path,estimated_steps=cost,next_approach_steps=next_cost,
                          close_steps=grip_steps,open_steps=7,candidate_index=rank,
                          contact_imbalance=imbalance,candidate_id=c.get("candidate_id"),object_id=info["object_id"],
                          destination_id=dst_info["object_id"],observation_id=frame,rank_cost=float(value))
                if best is None or value<best["rank_cost"]:best=item
        if best:paths.append(best)
    from transfer_routes import refine_paths
    paths=refine_paths(paths,result["candidates"],target,scene,model,stamp,control,start,start_rot,next_obj,dst)
    if result.get('candidates') and 'robustness' in result['candidates'][0]:
        paths=[p for p in paths if p['trajectory_check']=='sampled_urdf_depth']
    paths.sort(key=lambda p:p["rank_cost"])
    remaining=control["remaining_steps"]
    feasible_cost=min((p["estimated_steps"] for p in paths),default=None)
    if remaining is not None:paths=[p for p in paths if p["estimated_steps"]<=remaining]
    if not paths:
        if guarded and not expanded and feasible_cost is None:
            widened=complete_plans(store,args,info,target,scene,model,stamp,result,expanded=True)
            widened['placement_search']=dict(mode='alternate_sites_and_yaws',first_pass=dict(rejected))
            return widened
        reason="insufficient_remaining_steps" if feasible_cost is not None else "no_feasible_observed_transfer"
        return dict(status="UNKNOWN",reason=reason,observation_id=frame,
                    instance_id=info["instance_id"],candidates=[],rejected_stages=dict(rejected),
                    step_budget={"remaining":remaining,"least_feasible_estimate":feasible_cost})
    ranked=guarded and 'reliability_score' in result['candidates'][0]
    if guarded:
        # Trim only after downstream feasibility, before calculating switch references.
        if ranked:
            paths.sort(key=lambda p:contact_cost_key(result['candidates'][p['candidate_index']],p))
        else:
            paths.sort(key=lambda p:p["candidate_index"])
        paths=paths[:args.get("top_k",3)]
    later=args.get("later_goals",0)
    observed=args.get("_transfer_costs",[])
    typical_steps=int(np.median(observed)) if observed else min(p["estimated_steps"] for p in paths)
    for path in paths:
        reserve=later*typical_steps
        headroom=None if remaining is None else remaining-path["estimated_steps"]-reserve
        options=[]
        for alternate in paths:
            if path is alternate:continue
            first=path["contact"];second=alternate["contact"]
            distance=math.dist(first["position_m"],second["position_m"])
            angle=2*math.acos(min(1.,abs(np.dot(first["orientation_xyzw"],second["orientation_xyzw"]))))
            min_depth=max(result["candidates"][p["candidate_index"]].get("depth_resolution_m",.005)
                          for p in (path,alternate))
            if distance<.005 and abs(first["position_m"][2]-second["position_m"][2])<min_depth and angle<.22:continue
            start=path["inspection"];approach=alternate["approach"]
            step_count,possible=move_steps(start["position_m"],approach["position_m"],start["orientation_xyzw"],
                                            approach["orientation_xyzw"],approach["speed_scale"],control)
            if possible:
                retry_prefix=path["open_steps"]+step_count+sum(alternate[key]["estimated_steps"] for key in ("contact","inspection"))+alternate["close_steps"]
                retry_remaining=path["open_steps"]+step_count+alternate["estimated_steps"]-approach["estimated_steps"]
                options.append((retry_remaining,retry_prefix,alternate["candidate_index"]))
        options.sort()
        path["source_rank"]=path["candidate_index"]
        path["switch_options"]=[dict(source_rank=i,steps_to_recheck=prefix,steps_to_completion=total) for total,prefix,i in options[:2]]
        path["estimated_later_steps"]=reserve
        if options:
            prefix_spent=sum(path[k]["estimated_steps"] for k in ("approach","contact","inspection"))+path["close_steps"]
            retry_total=prefix_spent+options[0][0]+reserve
            path["retry_fits_budget"]=remaining is None or retry_total<=remaining
            path["switch_to_completion"]=options[0][0]
        else:path["retry_fits_budget"]=False
        path["retry_headroom"]=headroom
    # Retain the nondominated front on contact ranking, balance and complete path cost.
    def axes(p):
        return (p["source_rank"],p["contact_imbalance"],p["estimated_steps"]+p["next_approach_steps"])
    for p in paths:
        p["dominated"]=any(other is not p and all(x<=y for x,y in zip(axes(other),axes(p))) and axes(other)!=axes(p)
                           for other in paths)
    if ranked:
        paths.sort(key=lambda p:contact_cost_key(result['candidates'][p['source_rank']],p))
    else:
        paths.sort(key=lambda p:(p["dominated"],p["source_rank"]//(1 if 'robustness' in result['candidates'][0] else 2),p["estimated_steps"]+p["next_approach_steps"],
                                 not p["retry_fits_budget"],p["source_rank"]))
    chosen=paths[0]
    for path in paths:
        path["effect_requirements"]={"payload_held":{"after":["contact","close","inspection"],
            "evidence":"current post-inspection observation and original target instance",
            "gates":["clearance","transit","release"]}}
        path["rank_cost"]=path["estimated_steps"]+path["next_approach_steps"]
    ordered=[result["candidates"][p["source_rank"]] for p in paths]
    for index,path in enumerate(paths):path["candidate_index"]=index
    alternatives=paths[1:] if guarded else [next(p for p in paths if p["source_rank"]==alt["source_rank"]) for alt in chosen["switch_options"]]
    return result | ordered[0] | dict(candidates=ordered,operation_plan=chosen,alternatives=alternatives,
                 step_budget={"remaining":remaining,"estimated":chosen["estimated_steps"],"later_goals":later,
                              "later_estimate":chosen["estimated_later_steps"],"headroom":chosen["retry_headroom"],
                              "basis":"same_acb_measured" if observed else "current_feasible_plan"},
                 recovery_operation=args.get("_feedback_operation"),feasibility=chosen["trajectory_check"])


def contact_cost_key(candidate,path):
    """Order already feasible paths, without mixing score and step units."""
    return (-candidate['reliability_score'],-candidate['E'],path['estimated_steps'],
            -(candidate.get('confidence') or 0.))

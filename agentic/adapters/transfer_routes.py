"""Shortcut candidate paths while retaining measured payload, arm and observation constraints."""
import math
import numpy as np
from scipy.spatial.transform import Rotation
from control_cost import interpolation_fits
from observed_collision import ObservedCollision


def extended_exit(model,samples):
    # WidowX elbow is straight when the upper arm aligns with the
    # forearm's local +X. A successful release here can strand the next
    # approach on the opposite elbow branch. Use the measured URDF offsets.
    if not hasattr(model,'origins'):return False
    x,_,z=model.origins[2][:3,3]
    straight=-math.atan2(z,x)
    return any(s['stage'] in ('transit','retreat') and
               s['current_joints_rad'][2]<=straight+.10 for s in samples)


def refine_paths(paths,candidates,target,scene,model,stamp,control,start,start_rot,next_obj,destination,*,motion_audit=None,obstacle=None,rejections=None,fixed_from=None,plate_support=None):
    if not paths:return []
    collision=obstacle or ObservedCollision(model.urdf,model,scene,target.points_m)
    from scipy.spatial import cKDTree
    support_tree=cKDTree(destination.points_m)
    basis=Rotation.from_euler('z',target.yaw_rad).as_matrix()
    body=(target.points_m-target.center_m)@basis
    bounds=body.min(axis=0),body.max(axis=0)
    solves={}
    def configuration(p,r,opening,previous):
        # Equal poses reached on different joint branches are different solves.
        key=(p.tobytes(),r.as_quat().tobytes(),opening,previous.tobytes())
        if key not in solves:
            ik=model.solve_rotation(p,r.as_matrix(),seed=previous)
            clear=None
            if ik['status']=='FEASIBLE':
                clear=bool(collision.arm_clear(ik['joints_rad'],opening))
            solves[key]=(ik,clear)
        return solves[key]
    refined=[]
    vertical=np.array([0.,0.,1.])
    solved=set()
    limits=stamp['proprioception']
    for plan in paths:
        if plan['candidate_index'] in solved:continue
        natural=plan.get('strategy')=='natural'
        held='resume_from' in plan
        c=candidates[plan['candidate_index']]
        def point(key):return np.asarray(plan[key]['position_m'])
        release=point('release')
        if held:
            tip=probe=start
            rot=start_rot
        else:
            tip=point('contact');app=point('approach');probe=point('inspection')
            rot=Rotation.from_quat(plan['contact']['orientation_xyzw'])
        end=Rotation.from_quat(plan['release']['orientation_xyzw'])
        offset=target.center_m-tip
        release_clearance=max(.018,target.extent_m[2]*.65+.010)
        if natural:release_clearance=point('transit')[2]-release[2]
        dst=release+vertical*release_clearance
        retreat_dirs=[vertical*release_clearance]
        if next_obj is not None:
            towards=next_obj.center_m[:2]-release[:2]
            retreat_dirs.append(np.r_[towards/max(.001,np.linalg.norm(towards))*release_clearance*.5,release_clearance])
        routes=[]
        axis=release[:2]-tip[:2];perp=np.r_[-axis[1],axis[0],0.]/max(.001,np.linalg.norm(axis))
        if fixed_from:
            # Recheck exactly the selected suffix against a new SWS scene. Never shortcut it.
            names=('approach_via','approach','contact','inspection','clearance','transit','release','retreat')
            route={k:plan[k] for k in names[names.index(fixed_from):] if k in plan}
            if plan.get('plate_action')=='adjust':
                route={'transit':route['transit']}
            elif (held and plan.get('plate_destination') and not plan.get('plate_action')
                  and not plan.get('place_on_support') and fixed_from in ('clearance','transit')):
                # Previously issued transit-only routes have no descent.
                route={k:v for k,v in route.items() if k not in ('release','retreat')}
            coords=[(k,point(k),Rotation.from_quat(v['orientation_xyzw'])) for k,v in route.items()]
            if not coords or coords[0][0]!=fixed_from:continue
            routes.append((route,coords))
        else:
            # Preserve the candidate inspection waypoint, including for thin objects.
            upper=dst.copy();upper[2]=max(probe[2],upper[2])
            middle=(probe+upper)/2
            detour=max(.025,min(.085,np.linalg.norm(target.extent_m[:2])*.5))
            options=[(None,dst),(None,upper),(middle+perp*detour,upper),(middle-perp*detour,upper),
                     (np.r_[probe[:2],point('transit')[2]],point('transit'))]
            if natural:
                # Rise before translating, never descend over the pickup site.
                via=np.r_[probe[:2],upper[2]] if upper[2]>probe[2]+1e-6 else None
                options=[(via,upper)]
                if via is not None:options.append((None,upper))
                # A measured landing column can be below the inspection lift.
                # Prefer one checked diagonal transfer, with the same 20 mm
                # transit clearance over the measured drop.
                if (plan.get('plate_destination') and plan.get('drop') and not held
                        and dst[2]<probe[2] and dst[2]>plan['drop']['obstacle_z_m']):
                    options.insert(0,(None,dst))
            for via,transit in options:
                for retreat_dir in retreat_dirs:
                    # Keep the calibrated contact approach unchanged when a shorter standoff is not verified.
                    coords=[] if held else [('approach',app,rot),('contact',tip,rot),('inspection',probe,rot)]
                    if c.get('approach_via'):
                        mid=c['approach_via']
                        coords.insert(0,('approach_via',np.asarray(mid['position_m']),Rotation.from_quat(mid['orientation_xyzw'])))
                    if via is not None:coords.append(('clearance',via,rot))
                    # New routes include the loaded descent, opening sweep and
                    # empty retreat. Keep old transit-only receipts replayable.
                    immediate=(natural and plan.get('plate_destination') and not plan.get('plate_action')
                               and not plan.get('place_on_support'))
                    opening_at=transit if immediate else release
                    coords.extend([('transit',transit,end),('release',opening_at,end),('retreat',opening_at+retreat_dir,end)])
                    pos=start;q=start_rot.as_quat();route={}
                    for name,pt,r in coords:
                        speed=plan.get(name,plan['transit'])['speed_scale'];quat=r.as_quat()
                        if natural and (np.any(pt<limits['workspace_min_m']) or np.any(pt>limits['workspace_max_m'])):
                            break
                        if not interpolation_fits(pos,pt,q,quat,speed,control):break
                        route[name]=dict(position_m=pt.tolist(),orientation_xyzw=quat.tolist(),speed_scale=speed)
                        pos,q=pt,quat
                    if len(route)==len(coords):routes.append((route,coords))
        best=None
        # Preserve the existing route enumeration, accepting the first validated route.
        trace=(motion_audit or {}).get(c.get('candidate_id'))
        # Reuse the exact checked prefix (including any required intermediate
        # waypoint), through contact only. Recheck the entire inspection lift.
        prefix=[]
        if trace:
            prefix=[s for s in trace[trace['mode']] if s['stage']!='inspection']
        reason='workspace_or_interpolation_limit'
        for route,coords in routes:
            from contact_quality import _sample_record
            samples=list(prefix)
            prev_q=np.asarray(prefix[-1]['current_joints_rad']) if prefix else model.current.copy()
            valid=True
            if prefix:
                last,old=tip,rot
                pending=coords[next(i for i,item in enumerate(coords) if item[0]=='inspection'):]
            else:
                last,old=start,start_rot
                pending=coords
            for name,p,r in pending:
                delta=(r*old.inv()).as_rotvec()
                count=max(1,math.ceil(np.linalg.norm(p-last)/.025),math.ceil(np.linalg.norm(delta)/.16))
                for index,a in enumerate(np.linspace(0,1,count+1)):
                    pos=(1-a)*last+a*p;at=Rotation.from_rotvec(a*delta)*old
                    opening=float(name in ('approach_via','approach','contact','retreat'))
                    ik,free=configuration(pos,at,opening,prev_q)
                    if (held or fixed_from in ('clearance','transit','release')) and free and not opening:
                        free=(model.opening_fraction is not None and
                              bool(collision.arm_clear(ik['joints_rad'],model.opening_fraction)))
                    sample=_sample_record(name,index,pos,at,prev_q,ik,model.bounds,free)
                    samples.append(sample)
                    if sample['reason']:
                        valid=False;break
                    prev_q=np.asarray(ik['joints_rad'])
                    if name not in ('clearance','transit','release'):continue
                    relative=at*rot.inv()
                    center=pos+relative.apply(offset)
                    support=support_tree if not natural and name=='release' and np.linalg.norm(pos-release)<=.008 else None
                    if plate_support is not None and name=='release' and np.linalg.norm(pos-release)<=.008:
                        support=plate_support
                    if not collision.payload_clear(center,relative.as_matrix()@basis,bounds,.003,support):
                        sample.update(reason='payload_collision',collision_free=False)
                        valid=False;break
                if not valid:break
                if natural and name=='release':
                    # At the stationary release TCP check the entire prismatic
                    # opening range, then validate the unloaded retreat separately.
                    if not all(collision.arm_clear(prev_q,float(o)) for o in np.linspace(0.,1.,17)):
                        samples[-1].update(reason='opening_collision',collision_free=False)
                        valid=False;break
                last,old=p,r
            if not valid:
                reason=samples[-1]['reason']
                if trace is not None:trace.setdefault('route_rejections',[]).append(samples[-1])
                continue
            best=plan.copy()
            if natural:best['opening_samples']=17
            if natural and not held and not fixed_from and plan.get('plate_destination'):
                best['_extended_exit']=extended_exit(model,samples)
            best.pop('clearance',None)
            best.update(route,trajectory_check='sampled_urdf_depth',self_filter=collision.removed)
            if 'drop' in plan and 'release' in route:
                dz=route['release']['position_m'][2]-float(release[2])
                best['drop']=dict(plan['drop'])
                for key in ('bottom_z_m','finger_z_m','bottom_gap_m'):
                    if key in best['drop']:best['drop'][key]+=dz
            pos=start;orientation=start_rot
            turn=travel=0.
            for _,p,r in coords:
                turn+=float((orientation.inv()*r).magnitude())
                travel+=float(np.linalg.norm(p-pos))
                pos,orientation=p,r
            joints=sum(float(np.linalg.norm(np.subtract(s['current_joints_rad'],s['previous_joints_rad']))) for s in samples)
            best.update(rotation_distance_rad=turn,joint_distance_rad=joints,translation_distance_m=travel)
            if trace is not None:
                trace.update(accepted_samples=samples,rotation_distance_rad=turn,joint_distance_rad=joints,
                             translation_distance_m=travel)
            break
        if best is not None:
            refined.append(best)
            solved.add(plan['candidate_index'])
        elif rejections is not None:
            rejections[reason]+=1
    return refined

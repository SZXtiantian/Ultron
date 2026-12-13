"""Shortcut candidate paths while retaining measured payload, arm and observation constraints."""
import math
import numpy as np
from scipy.spatial.transform import Rotation
from control_cost import interpolation_fits
from observed_collision import ObservedCollision


def refine_paths(paths,candidates,target,scene,model,stamp,control,start,start_rot,next_obj,destination,*,motion_audit=None):
    if not paths:return []
    collision=ObservedCollision(model.urdf,model,scene,target.points_m)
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
    for plan in paths:
        c=candidates[plan['candidate_index']]
        def point(key):return np.asarray(plan[key]['position_m'])
        tip=point('contact');release=point('release');app=point('approach');old_lift=point('inspection')
        rot=Rotation.from_quat(plan['contact']['orientation_xyzw']);end=Rotation.from_quat(plan['release']['orientation_xyzw'])
        offset=target.center_m-tip
        lifting=old_lift[2]-tip[2]
        # Separate the full measured thickness from its source by at least two arrival tolerances.
        visible=min(lifting,max(.023,target.extent_m[2]+.010))
        release_clearance=max(.018,target.extent_m[2]*.65+.010)
        dst=release+vertical*release_clearance
        retreat_dirs=[vertical*release_clearance]
        if next_obj is not None:
            towards=next_obj.center_m[:2]-release[:2]
            retreat_dirs.append(np.r_[towards/max(.001,np.linalg.norm(towards))*release_clearance*.5,release_clearance])
        routes=[]
        axis=release[:2]-tip[:2];perp=np.r_[-axis[1],axis[0],0.]/max(.001,np.linalg.norm(axis))
        for height in dict.fromkeys([visible,lifting]):
            probe=tip+vertical*height
            upper=dst.copy();upper[2]=max(probe[2],upper[2])
            middle=(probe+upper)/2
            detour=max(.025,min(.085,np.linalg.norm(target.extent_m[:2])*.5))
            for via,transit in [(None,dst),(None,upper),(middle+perp*detour,upper),(middle-perp*detour,upper),
                    (np.r_[probe[:2],point('transit')[2]],point('transit'))]:
                for retreat_dir in retreat_dirs:
                    # Keep the calibrated contact approach unchanged when a shorter standoff is not verified.
                    coords=[('approach',app,rot),('contact',tip,rot),('inspection',probe,rot)]
                    if c.get('approach_via'):
                        mid=c['approach_via']
                        coords.insert(0,('approach_via',np.asarray(mid['position_m']),Rotation.from_quat(mid['orientation_xyzw'])))
                    if via is not None:coords.append(('clearance',via,rot))
                    coords.extend([('transit',transit,end),('release',release,end),('retreat',release+retreat_dir,end)])
                    pos=start;q=start_rot.as_quat();route={}
                    for name,pt,r in coords:
                        speed=plan.get(name,plan['transit'])['speed_scale'];quat=r.as_quat()
                        if not interpolation_fits(pos,pt,q,quat,speed,control):break
                        route[name]=dict(position_m=pt.tolist(),orientation_xyzw=quat.tolist(),speed_scale=speed)
                        pos,q=pt,quat
                    if len(route)==len(coords):routes.append((route,coords))
        best=None
        # Preserve the existing route enumeration, accepting the first validated route.
        trace=(motion_audit or {}).get(c.get('candidate_id'))
        # Reuse the exact checked prefix (including any required intermediate
        # waypoint), through contact only. Inspection height varies by route.
        prefix=[]
        if trace:
            prefix=[s for s in trace[trace['mode']] if s['stage']!='inspection']
        for route,coords in routes:
            from contact_quality import _sample_record
            samples=list(prefix)
            prev_q=np.asarray(prefix[-1]['current_joints_rad']) if prefix else model.current.copy()
            valid=True
            if prefix:
                last,old=tip,rot
                pending=coords[2:]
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
                    sample=_sample_record(name,index,pos,at,prev_q,ik,model.bounds,free)
                    samples.append(sample)
                    if sample['reason']:
                        valid=False;break
                    prev_q=np.asarray(ik['joints_rad'])
                    if name not in ('clearance','transit','release'):continue
                    relative=at*rot.inv()
                    center=pos+relative.apply(offset)
                    support=support_tree if name=='release' and np.linalg.norm(pos-release)<=.008 else None
                    if not collision.payload_clear(center,relative.as_matrix()@basis,bounds,.003,support):
                        sample.update(reason='payload_collision',collision_free=False)
                        valid=False;break
                if not valid:break
                last,old=p,r
            if not valid:
                if trace is not None:trace.setdefault('route_rejections',[]).append(samples[-1])
                continue
            best=plan.copy()
            best.pop('clearance',None)
            best.update(route,trajectory_check='sampled_urdf_depth',self_filter=collision.removed)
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
        if best is not None:refined.append(best)
    return refined

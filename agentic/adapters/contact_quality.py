"""Measured parallel-jaw pad containment. All distances in the calibrated base frame (m)."""
import numpy as np

# Rounded upper envelope in the development pre-close receipts. Recalibrate for another tool.
TCP_M = .001
TCP_RAD = .01


def pad_depth(hand, pose, points, support, allow_reseat=False):
    """Translate a frozen proposal along base Z, without changing its wrist orientation.

    Target the lower part of the observed section with the distal edge of BOTH pads.
    Retain clearance for measured TCP and lever-arm error. Recheck collision and IK downstream.
    """
    axis = pose[:3, 2]
    if axis[2] >= 0:
        return pose
    local = (points - pose[:3, 3]) @ pose[:3, :3] - hand.descriptor['offset_open']
    radius = np.asarray(hand.descriptor['extents_open']) / 2
    section = points[np.all(abs(local[:, :2]) < radius[:2], axis=1)]
    if len(section) < 12:
        return pose
    low = min((v @ pose[2, :3]).min() for _, v, _ in hand.hulls) + pose[2, 3] - support
    if low < 0 and not allow_reseat:
        return pose
    height = float(np.quantile(section[:, 2], .90)) - support
    # Pad must overlap the section's mid-height even under nominal arrival error.
    reserve = TCP_M + np.linalg.norm(radius) * TCP_RAD
    if height <= 2 * reserve:
        return pose
    dz = max(2 * reserve, height / 4) - low
    if abs(dz) > min(height, radius[2]) or (dz > 0 and low >= reserve):
        return pose
    trial = pose.copy()
    trial[2, 3] += dz
    return trial


def robustness(hand, pose, cloud, outside, support, error):
    """GPG-style opposed pad volumes, with deterministic pose perturbations (not force closure)."""
    from scipy.spatial.transform import Rotation
    ctr = np.asarray(hand.descriptor['offset_open'])
    half = np.asarray(hand.descriptor['extents_open']) / 2
    gap = hand.closed_extent[0] / 2
    rot = pose[:3,:3]
    center = pose[:3,3] + rot @ ctr
    # Empty space within the open jaws is swept by the two closing links.
    other = (outside-center) @ rot
    # Bound closing sweep by the observed opposed faces, excluding the space
    # between the contacts. Ignore only samples co-located with the segmented surface.
    hit = np.all(np.abs(other) <= half + TCP_M, axis=1)
    if hit.any():
        from scipy.spatial import cKDTree
        distance=cKDTree(cloud).query(outside[hit])[0]
        if np.any(distance > error):
            return None
    low = min((v @ rot[2]).min() for _,v,_ in hand.hulls) + pose[2,3] - support
    if low < TCP_M:
        return None
    section = cloud[np.all(np.abs((cloud-center)@rot) < half,axis=1)]
    if len(section) < 6:
        return None
    thickness = float(np.quantile(section[:,2], .9)) - support
    # Tilt makes the two distal edges enter at different heights.
    edge = low + abs(rot[2,0]) * 2 * half[0]
    engagement = (thickness-edge-error) / max(error,thickness)
    if engagement <= 0:
        return None
    delta = np.eye(3)
    offsets = np.vstack([np.zeros(3), delta, -delta, np.zeros((6,3))]) * error
    turns = np.vstack([np.zeros((7,3)),delta,-delta]) * TCP_RAD
    # Rotate about the fingertip, not the camera origin.
    pivot = center + rot[:,2]*half[2]
    near = cloud[np.linalg.norm(cloud-center,axis=1) < np.linalg.norm(half)+error]
    samples = (near-pivot) @ (Rotation.from_rotvec(turns).as_matrix() @ rot)
    samples += (pivot-center) @ rot - offsets[:,None,:]
    supports=[]
    for local in samples:
        pad = local[np.all(np.abs(local) < half,axis=1)]
        left,right = pad[pad[:,0]<-gap],pad[pad[:,0]>gap]
        if min(len(left),len(right)) < 3:
            supports.append(0.)
            continue
        # Require overlapping material along the finger pads, suppress isolated edge pixels.
        l,r = (np.quantile(side[:,1:], [.05,.95],axis=0) for side in (left,right))
        common = np.maximum(0.,np.minimum(l[1],r[1])-np.maximum(l[0],r[0]))
        supports.append(float(np.prod(common)))
    if not supports[0]:
        return None
    return dict(engagement_ratio=engagement,valid_samples=int(np.count_nonzero(supports)),sample_count=len(supports),
                lower_pad_overlap_mm2=float(np.quantile(supports,.25)*1e6),
                position_probe_m=error,rotation_probe_rad=TCP_RAD,table_clearance_m=float(low))


def _sample_record(stage,index,position,rotation,previous,result,bounds,collision_free):
    q=np.asarray(result['joints_rad'])
    delta=float(np.max(np.abs(q-previous)))
    outside=bool(np.any(q<bounds[0]) or np.any(q>bounds[1]))
    reason=('joint_limit' if outside or result.get('joint_limit') else
            'joint_branch_discontinuity' if result.get('branch_jump') else
            'intermediate_ik_unresolved' if result['status']!='FEASIBLE' else
            'joint_branch_discontinuity' if delta>1.25 else
            'arm_collision' if collision_free is False else None)
    return dict(stage=stage,sample_index=index,position_m=position.tolist(),
                orientation_xyzw=rotation.as_quat().tolist(),ik_status=result['status'],
                translation_error_m=result['translation_error_m'],rotation_error_rad=result['rotation_error_rad'],
                previous_joints_rad=previous.tolist(),current_joints_rad=q.tolist(),
                max_joint_delta_rad=delta,collision_free=collision_free,reason=reason)


def _sample_record(stage,index,position,rotation,previous,result,bounds,collision_free):
    q=np.asarray(result['joints_rad'])
    delta=float(np.max(np.abs(q-previous)))
    outside=bool(np.any(q<bounds[0]) or np.any(q>bounds[1]))
    reason=('joint_limit' if outside or result.get('joint_limit') else
            'joint_branch_discontinuity' if result.get('branch_jump') else
            'intermediate_ik_unresolved' if result['status']!='FEASIBLE' else
            'joint_branch_discontinuity' if delta>1.25 else
            'arm_collision' if collision_free is False else None)
    return dict(stage=stage,sample_index=index,position_m=position.tolist(),
                orientation_xyzw=rotation.as_quat().tolist(),ik_status=result['status'],
                translation_error_m=result['translation_error_m'],rotation_error_rad=result['rotation_error_rad'],
                previous_joints_rad=previous.tolist(),current_joints_rad=q.tolist(),
                max_joint_delta_rad=delta,collision_free=collision_free,reason=reason)


def approach_clear(model, collision, stamp, approach, tip, inspection, orientation, *, samples=None, via=None, baseline=False, original_route=False):
    """Sample the controller's Cartesian interpolation and continuous joint branch."""
    from scipy.spatial.transform import Rotation
    flange=np.asarray(stamp['proprioception']['flange_pose_base'])
    last=flange[:3,3]+flange[:3,:3]@model.tip_offset
    current=Rotation.from_matrix(flange[:3,:3])
    goal=Rotation.from_matrix(orientation)
    joints=model.current.copy()
    stages=[("approach",approach,goal),("contact",tip,goal),("inspection",inspection,goal)]
    if via is not None:stages.insert(0,("approach_via",*via))
    for name,end,goal in stages:
        turn=(goal*current.inv()).as_rotvec()
        n=max(1,int(np.ceil(max(np.linalg.norm(end-last)/.025,np.linalg.norm(turn)/.16))))
        for index,f in enumerate(np.linspace(1/n,1,n),1):
            r=Rotation.from_rotvec(f*turn)*current
            pos=last+f*(end-last)
            q=model.solve_rotation(pos,r.as_matrix(),seed=None if baseline else joints)
            new=np.asarray(q['joints_rad'])
            valid=q['status']=='FEASIBLE' and np.max(abs(new-joints))<=1.25
            # f706edd checked the terminal approach sample and all contact/lift
            # samples. Only an independently admitted, unchanged Cartesian path
            # may retain that scope. Newly feasible paths check every sample.
            check=via is not None or name!='approach' or f==1 or not (baseline or original_route)
            free=bool(collision.arm_clear(new,float(name!='inspection'))) if valid and check else None
            if samples is not None:
                samples.append(_sample_record(name,index,pos,r,joints,q,model.bounds,free))
            if not valid or free is False:return False
            joints=new
        last,current=end,goal
    return True


def approach_path(model,collision,stamp,approach,tip,inspection,orientation,audit,*,alternatives):
    """Retain the original direct path or explicitly validate a new one."""
    from scipy.spatial.transform import Rotation
    args=(model,collision,stamp,approach,tip,inspection,orientation)
    prior=[]
    original=approach_clear(*args,samples=prior,baseline=True)
    audit['baseline']=prior
    audit['original_route']=original
    samples=audit['direct']=[]
    if approach_clear(*args,samples=samples,original_route=original):
        return dict(mode='direct',samples=samples)
    if not alternatives:return None
    flange=np.asarray(stamp['proprioception']['flange_pose_base'])
    start=flange[:3,3]+flange[:3,:3]@model.tip_offset
    for mode,p,r in (('rotate_first',start,Rotation.from_matrix(orientation)),
                     ('translate_first',approach,Rotation.from_matrix(flange[:3,:3]))):
        samples=audit[mode]=[]
        if approach_clear(*args,samples=samples,via=(p,r)):
            return dict(mode=mode,samples=samples,
                        via=dict(position_m=p.tolist(),orientation_xyzw=r.as_quat().tolist(),speed_scale=1.))
    return None


def surface_normals(cloud,tree=None):
    """PCA normals on the visible organized-depth surface. Signs are resolved per contact."""
    from scipy.spatial import cKDTree
    if tree is None:tree=cKDTree(cloud)
    _,indices=tree.query(cloud,k=min(16,len(cloud)))
    patches=cloud[indices].astype(float)
    patches-=patches.mean(1,keepdims=True)
    return np.linalg.eigh(patches.transpose(0,2,1)@patches)[1][:,:,0]


def contact_pair(cloud, normals, pose, hand):
    """Estimate parallel-jaw contact faces and the minimum friction-cone angle.

    Contact-GraspNet contact frames and GPG opposing volumes, with no assumed friction coefficient.
    Observed surfaces are a lower bound on area. Missing normals are not force measurements.
    """
    rot=pose[:3,:3]
    local=(cloud-pose[:3,3])@rot-hand.descriptor['offset_open']
    half=np.asarray(hand.descriptor['extents_open'])/2
    inside=np.all(abs(local)<half,axis=1)
    faces=[]
    for sign in (-1,1):
        x=local[:,0]*sign
        zone=inside&(x>=hand.closed_extent[0]/2)
        if zone.sum()<3:
            return dict(opposed_patch=False,faces=faces,friction_cone_angle_rad=float(np.pi/2))
        boundary=np.quantile(x[zone],.90)
        patch=zone&(x>=boundary-2*TCP_M)
        axis=sign*rot[:,0]
        dirs=normals[patch]
        normal=np.median(dirs*np.where(dirs@axis<0,-1.,1.)[:,None],axis=0)
        normal/=max(1e-9,np.linalg.norm(normal))
        yz=local[patch,1:]
        cells=np.unique(np.floor(yz/TCP_M),axis=0)
        faces.append(dict(point_m=np.median(cloud[patch],axis=0).tolist(),normal=normal.tolist(),
                          occupied_pad_mm2=int(len(cells)),samples=int(patch.sum())))
    chord=np.subtract(faces[1]['point_m'],faces[0]['point_m'])
    chord/=max(np.linalg.norm(chord),1e-9)
    cosine=min(np.dot(faces[0]['normal'],-chord),np.dot(faces[1]['normal'],chord))
    return dict(faces=faces,opposed_patch=bool(cosine>0 and min(f['occupied_pad_mm2'] for f in faces)>=3),
                friction_cone_angle_rad=float(np.arccos(np.clip(cosine,-1,1))))


def batch_ik(model, targets):
    """Batched damped Jacobian updates. Retain the bounded URDF solver for unresolved cases."""
    if not targets:
        return []
    from scipy.spatial.transform import Rotation
    from ladder_kinematics import CANONICAL_TO_WIDOWX
    size=len(targets)
    xyz=np.array([p for p,_ in targets])
    rot=np.array([r for _,r in targets])@CANONICAL_TO_WIDOWX
    lo,hi=model.bounds
    q=np.tile(np.clip(model.current,lo,hi),(size,1))
    records=[None]*size
    for _ in range(14):
        chain=np.tile(np.eye(4),(size,1,1))
        mounts,axes=[],[]
        for j,(mount,axis) in enumerate(zip(model.origins,model.axes)):
            chain=chain@mount
            mounts.append(chain[:,:3,3].copy())
            axes.append(chain[:,:3,:3]@axis)
            chain[:,:3,:3]=chain[:,:3,:3]@Rotation.from_rotvec(q[:,j,None]*axis).as_matrix()
        fk=chain@model.tail
        tcp=fk[:,:3,3]+fk[:,:3,:3]@CANONICAL_TO_WIDOWX.T@model.tip_offset
        turn=Rotation.from_matrix(rot@fk[:,:3,:3].transpose(0,2,1)).as_rotvec()
        dt,da=np.linalg.norm(tcp-xyz,axis=1),np.linalg.norm(turn,axis=1)
        done=(dt<.0002)&(da<.002)
        for k in np.flatnonzero(done):
            records[k]=dict(status='FEASIBLE',joints_rad=q[k].tolist(),translation_error_m=float(dt[k]),
                            rotation_error_rad=float(da[k]),link=model.link,solver='batched_urdf')
        if done.all():
            break
        axis=np.stack(axes,axis=1)
        linear=np.cross(axis,tcp[:,None,:]-np.stack(mounts,axis=1))
        jt=np.concatenate([linear,.15*axis],axis=2)
        delta=np.concatenate([xyz-tcp,.15*turn],axis=1)[:,:,None]
        dq=np.linalg.solve(jt@jt.transpose(0,2,1)+1e-5*np.eye(6),jt@delta)[:,:,0]
        q[~done]=np.clip((q+np.clip(dq,-.3,.3))[~done],lo,hi)
    return [r if r else model.solve_rotation(*targets[i]) for i,r in enumerate(records)]


class ContactFrame:
    """Per-observation work buffers. Never shared between objects or planner calls."""
    def __init__(self, hand, cloud, outside, support, collision_fn, *, normals=None, error=None):
        from scipy.spatial import cKDTree
        self.tree=cKDTree(cloud)
        self.normals=surface_normals(cloud,self.tree) if normals is None else normals
        self.pitch=float(np.median(self.tree.query(cloud[::4],k=2)[0][:,1]))
        self.error=TCP_M+2*self.pitch if error is None else error
        self.object_center=np.median(cloud,axis=0)
        self.radius=max(self.error,float(np.quantile(np.linalg.norm(cloud-self.object_center,axis=1),.9)))
        self.half=np.asarray(hand.descriptor['extents_open'])/2
        self.ctr=np.asarray(hand.descriptor['offset_open'])
        self.outside=outside[np.argsort(outside[:,2])]
        self.indexed=(self.outside,np.ascontiguousarray(self.outside[:,2]))
        self.check=collision_fn
        self.cache={}
        self.audit=[]
        self.proposals={}
        self.vertices=np.concatenate([v for _,v,_ in hand.hulls])

    def closure_blocked(self,center,rot):
        bound=np.abs(rot)@(self.half+TCP_M)
        pts,z=self.indexed
        local=pts[np.searchsorted(z,center[2]-bound[2]):np.searchsorted(z,center[2]+bound[2],side='right')]
        if not len(local):return False
        local=local[np.all(abs(local[:,:2]-center[:2])<=bound[:2]+1e-8,axis=1)]
        hit=np.all(abs((local-center)@rot)<=self.half+TCP_M,axis=1)
        return bool(hit.any() and np.any(self.tree.query(local[hit])[0]>self.error))


def _frame(hand,cloud,normals,outside,support,error,check=None):
    if isinstance(outside,ContactFrame):return outside
    if check is None:
        from graspgenx_ladder import observed_collision
        check=observed_collision
    return ContactFrame(hand,cloud,outside,support,check,normals=normals,error=error)


def nominal_contact_quality(hand,pose,cloud,normals,outside,support,error):
    frame=_frame(hand,cloud,normals,outside,support,error)
    key=pose.tobytes()
    if key in frame.cache:return frame.cache[key]
    rot=pose[:3,:3]
    trans=pose[:3,3]
    half=frame.half
    center=trans+rot@frame.ctr
    q=dict(Q=0.,E=0.,A=0.,N=0.,G=0.,valid=False,contact_valid=False,collision_free=False,
           reject_reason=None,faces=[],opposed_patch=False)
    frame.cache[key]=q
    def reject(reason):
        q['reject_reason']=reason
        return q
    if rot[2,2]>=0:return reject('approach_from_below_support')
    low=float((frame.vertices@rot[2]).min()+trans[2]-support)
    q['table_clearance_m']=low
    if low<TCP_M:return reject('support_collision' if low<0 else 'support_clearance')
    reason=frame.check(hand,pose,frame.indexed,support,.075)
    if reason:return reject(reason)
    if frame.check(hand,pose,cloud,support,.075,margin=-.001):
        return reject('target_intersects_open_link')
    if frame.closure_blocked(center,rot):return reject('closing_sweep_obstructed')
    q['collision_free']=True
    local=(cloud-trans)@rot-frame.ctr
    mask=np.all(abs(local)<half,axis=1)
    section=cloud[mask]
    if len(section)<6:return reject('insufficient_section')
    pad=local[mask]
    gap=hand.closed_extent[0]/2
    left=pad[pad[:,0]<-gap]
    right=pad[pad[:,0]>gap]
    if min(len(left),len(right))<3:return reject('missing_opposing_contact')
    thickness=float(np.quantile(section[:,2],.9)-support)
    engagement=(thickness-low-abs(rot[2,0])*2*half[0]-error)/max(error,thickness)
    if engagement<=0:return reject('nonpositive_engagement')
    q['E']=float(np.clip(engagement,0.,1.))
    l,r=(np.quantile(side[:,1:],[.05,.95],axis=0) for side in (left,right))
    overlap=float(np.prod(np.maximum(0.,np.minimum(l[1],r[1])-np.maximum(l[0],r[0]))))
    if overlap<=0:return reject('no_visible_overlap')
    area=float(np.clip(overlap/max(1e-9,4*half[1]*half[2]),0.,1.))
    pair=contact_pair(cloud,normals,pose,hand)
    normal=float(np.clip(np.cos(pair['friction_cone_angle_rad']),0.,1.)) if pair['opposed_patch'] else 0.
    gravity=0.
    if len(pair['faces'])==2:
        grasp_center=np.mean([f['point_m'] for f in pair['faces']],axis=0)
        lever=np.linalg.norm(np.cross(frame.object_center-grasp_center,[0.,0.,-1.]))
        gravity=1.-float(np.clip(lever/frame.radius,0.,1.))
    q.update(pair)
    q.update(A=area,N=normal,G=gravity,valid=True,contact_valid=True,
             Q=.60*q['E']+.15*area+.15*normal+.10*gravity,overlap_m2=overlap)
    return q


def pose_id(pose,source):
    from hashlib import sha256
    return sha256(source.encode()+np.ascontiguousarray(pose,dtype='<f8').tobytes()).hexdigest()[:24]


def refine_depth(hand,pose,cloud,normals,outside,support,error,collision_fn):
    """Search signed displacements. Every evaluated pose remains in the observation audit."""
    frame=_frame(hand,cloud,normals,outside,support,error,collision_fn)
    pose=np.asarray(pose,dtype=float)
    approach=pose[:3,2]
    family=pose_id(pose,'proposal')
    analytic=pad_depth(hand,pose,cloud,support,allow_reseat=True)
    d0=float(pose[2,3]-analytic[2,3])
    rows=[]
    def evaluate(trial,axis,depth,stage):
        q=nominal_contact_quality(hand,trial,cloud,normals,frame,support,error)
        record=dict(q,model_pose=trial.tolist(),proposal_pose=pose.tolist(),family_id=family,
                    variant_id=pose_id(trial,family),depth_delta_m=float(depth),
                    refinement_axis=axis,stage=stage,nominal_quality=q['Q'])
        rows.append(record)
        return record
    evaluate(pose,'base_z',0.,'original')
    evaluate(analytic,'base_z',d0,'analytic')
    half=frame.half
    local=(cloud-pose[:3,3])@pose[:3,:3]-frame.ctr
    section=cloud[np.all(abs(local[:,:2])<half[:2],axis=1)]
    if len(section)>=12 and approach[2]<0:
        height=float(np.quantile(section[:,2],.90)-support)
        low=float((frame.vertices@pose[2,:3]).min()+pose[2,3]-support)
        reserve=TCP_M+np.linalg.norm(half)*TCP_RAD
        radius=min(.012,height,float(half[2]))
        directions=[('base_z',np.array([0.,0.,-1.]))]
        if -approach[2]<np.cos(np.deg2rad(15)):
            directions.append(('approach',approach))
        coarse=[]
        for axis,vector in directions:
            a=-radius
            b=min(radius,(low-reserve)/(-vector[2]))
            if b<a:continue
            seed=d0*(-vector[2])
            values=np.unique(np.r_[np.arange(a,b+1e-9,.002),a,b,np.clip(0.,a,b),np.clip(seed,a,b)])
            for depth in values:
                trial=pose.copy()
                trial[:3,3]+=depth*vector
                row=evaluate(trial,axis,depth,'coarse')
                if row['valid']:coarse.append((row,vector,a,b))
        used=[]
        for row,vector,a,b in sorted(coarse,key=lambda item:-item[0]['Q']):
            if any(np.allclose(row['model_pose'],s,rtol=0.,atol=1.e-10) for s in used):continue
            used.append(row['model_pose'])
            for delta in (-.001,-.0005,0.,.0005,.001):
                depth=row['depth_delta_m']+delta
                if not a<=depth<=b:continue
                trial=pose.copy()
                trial[:3,3]+=depth*vector
                evaluate(trial,row['refinement_axis'],depth,'fine')
            if len(used)==2:break
    # Preserve both anchor roles even if the solver returns the original pose.
    # Nominal contact quality selects the new point only. C0 gates all three.
    kept=rows[:2]
    for row in sorted(rows[2:],key=lambda item:-item['Q']):
        if not row['valid']:continue
        if any(np.allclose(row['model_pose'],v['model_pose'],rtol=0.,atol=1e-10) for v in kept):
            row['reject_reason']='same_pose'
        elif len(kept)==3:
            row['reject_reason']='not_best_search_depth'
        else:
            kept.append(row)
    for row in kept:row['retained']=True
    frame.audit.extend(rows)
    return kept


def refine_draw(hand,poses,scores,cloud,frame,support,collision_fn):
    variants=[]
    for i,(base,confidence) in enumerate(zip(poses,scores)):
        pos=len(frame.audit)
        kept=refine_depth(hand,base,cloud,frame.normals,frame,support,frame.error,collision_fn)
        family=pose_id(base,'graspgenx/'+str(i))
        for row in frame.audit[pos:]:
            row.update(family_id=family,parent_sample_index=i,model_confidence=float(confidence),
                       variant_id=pose_id(np.array(row['model_pose']),family))
        variants.extend(kept)
    return variants


def robust_contact_quality(hand,pose,cloud,normals,outside,support,error):
    from scipy.spatial.transform import Rotation
    frame=_frame(hand,cloud,normals,outside,support,error)
    R,t=pose[:3,:3],pose[:3,3]
    half,ctr=frame.half,frame.ctr
    pivot=t+R@ctr+R[:,2]*half[2]
    axes=np.r_[np.eye(3),-np.eye(3)]
    delta=np.r_[np.zeros((1,3)),axes*error,np.zeros((6,3))]
    omega=np.r_[np.zeros((7,3)),axes*TCP_RAD]
    perturbed=np.tile(np.eye(4),(13,1,1))
    rp=R@Rotation.from_rotvec(omega).as_matrix()
    perturbed[:,:3,:3]=rp
    perturbed[:,:3,3]=pivot-rp[:,:,2]*half[2]+delta@R.T-rp@ctr
    perturbed[0]=pose
    values=[nominal_contact_quality(hand,p,cloud,normals,frame,support,error) for p in perturbed]
    scores=[v['Q'] if v['valid'] else 0. for v in values]
    engagement=[v['E'] for v in values]
    return dict(engagement_samples=engagement,area_samples=[v['A'] for v in values],
                normal_samples=[v['N'] for v in values],gravity_samples=[v['G'] for v in values],
                quality_samples=scores,perturbation_rejections=[v['reject_reason'] for v in values],
                contact_valid_samples=sum(v['contact_valid'] for v in values),
                collision_free_samples=sum(v['collision_free'] for v in values),
                reliability_score=float(.70*np.quantile(scores,.10)+.30*np.mean(scores)),
                engagement_lower=float(np.quantile(engagement,.10)),quality_min=float(min(scores)),
                position_probe_m=error,rotation_probe_rad=TCP_RAD,sample_count=13)

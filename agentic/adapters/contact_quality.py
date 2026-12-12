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


def approach_clear(model, collision, stamp, approach, tip, inspection, orientation):
    """Sample the controller's Cartesian interpolation and continuous joint branch."""
    from scipy.spatial.transform import Rotation
    flange=np.asarray(stamp['proprioception']['flange_pose_base'])
    last=flange[:3,3]+flange[:3,:3]@model.tip_offset
    current=Rotation.from_matrix(flange[:3,:3])
    goal=Rotation.from_matrix(orientation)
    joints=model.current
    for i,end in enumerate((approach,tip,inspection)):
        turn=(goal*current.inv()).as_rotvec()
        n=max(1,int(np.ceil(max(np.linalg.norm(end-last)/.025,np.linalg.norm(turn)/.16))))
        for f in np.linspace(1/n,1,n):
            r=Rotation.from_rotvec(f*turn)*current
            q=model.solve_rotation(last+f*(end-last),r.as_matrix())
            if q['status']!='FEASIBLE':
                return False
            new=np.asarray(q['joints_rad'])
            if np.max(abs(new-joints))>1.25 or ((i or f==1) and not collision.arm_clear(new,float(i!=2))):
                return False
            joints=new
        last,current=end,goal
    return True


def surface_normals(cloud):
    """PCA normals on the visible organized-depth surface. Signs are resolved per contact."""
    from scipy.spatial import cKDTree
    _,indices=cKDTree(cloud).query(cloud,k=min(16,len(cloud)))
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

"""Bounded inverse kinematics using the installed device URDF and public joint telemetry."""
from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation


NAMES=('waist','shoulder','elbow','forearm_roll','wrist_angle','wrist_rotate')
# LADDER robots/simpler/proprio.py, rotation_control_canonical_to_env (MIT).
CANONICAL_TO_WIDOWX=np.array([[0,0,1],[0,-1,0],[1,0,0]],dtype=float)


def transform(rotation,translation):
    matrix=np.eye(4)
    matrix[:3,:3]=rotation
    matrix[:3,3]=translation
    return matrix


def origin(joint):
    element=joint.find('origin')
    fields=element.attrib if element is not None else {}
    return transform(Rotation.from_euler('xyz',np.fromstring(fields.get('rpy','0 0 0'),sep=' ')).as_matrix(),
                     np.fromstring(fields.get('xyz','0 0 0'),sep=' '))


class WidowXModel:
    def __init__(self,urdf,telemetry):
        self.urdf=urdf
        xml=ET.parse(Path(urdf)).getroot()
        joints={j.get('name'):j for j in xml.findall('joint')}
        self.origins=[origin(joints[n]) for n in NAMES]
        self.axes=[np.fromstring(joints[n].find('axis').get('xyz'),sep=' ') for n in NAMES]
        self.bounds=tuple(np.array([float(joints[n].find('limit').get(k)) for n in NAMES]) for k in ('lower','upper'))
        self.current=np.asarray(telemetry['joint_positions_rad'],dtype=float)[:6]
        self.home=np.asarray(telemetry['initial_rotation'])
        self.tip_offset=np.asarray(telemetry['flange_tip_offset'])
        measured_joints=telemetry['joint_positions_rad']
        self.opening_fraction=None
        if len(measured_joints)>6 and 'left_finger' in joints:
            limit=joints['left_finger'].find('limit')
            lo,hi=float(limit.get('lower')),float(limit.get('upper'))
            if lo-.0001<=measured_joints[6]<=hi+.0001:
                self.opening_fraction=float(np.clip((measured_joints[6]-lo)/(hi-lo),0,1))
        self.cache={}
        if self.current.shape!=(6,):raise ValueError('six_measured_joints_required')
        measured=np.asarray(telemetry['flange_pose_base'],dtype=float).copy()
        measured[:3,:3]=measured[:3,:3]@CANONICAL_TO_WIDOWX
        wrist=self.wrist(self.current)
        links={joints[NAMES[-1]].find('child').get('link'):np.eye(4)}
        for j in xml.findall('joint'):
            parent=j.find('parent').get('link')
            if j.get('type')=='fixed' and parent in links:
                links[j.find('child').get('link')]=links[parent]@origin(j)
        self.link=None
        for name,tail in links.items():
            actual=wrist@tail
            error=Rotation.from_matrix(actual[:3,:3].T@measured[:3,:3]).magnitude()
            if np.linalg.norm(actual[:3,3]-measured[:3,3])<.001 and error<.01:
                self.link=name
                self.tail=tail
                break
        if self.link is None:raise ValueError('urdf_disagrees_with_measured_flange')

    def wrist(self,q):
        matrix=np.eye(4)
        for mount,axis,angle in zip(self.origins,self.axes,q):
            matrix=matrix@mount@transform(Rotation.from_rotvec(axis*angle).as_matrix(),[0,0,0])
        return matrix

    def solve(self,tip,yaw,pitch=0.):
        key=(*map(float,tip),float(yaw),float(pitch))
        if key not in self.cache:
            self.cache[key]=self._solve(tip,yaw,pitch)
        return self.cache[key]

    def _solve(self,tip,yaw,pitch):
        rot=Rotation.from_euler('ZY',[yaw,pitch]).as_matrix()@self.home
        return self.solve_rotation(tip,rot)

    def solve_rotation(self,tip,rot,seed=None):
        goal=transform(rot@CANONICAL_TO_WIDOWX, np.asarray(tip)-rot@self.tip_offset)
        # On the matched WX250S chain the last translation is parallel to the roll
        # axis, so the wrist-angle pivot is fixed by a requested tip pose. Triangle
        # inequality gives a necessary reach bound independent of a numerical IK seed.
        wrist=goal@np.linalg.inv(self.tail)
        pivot=wrist[:3,3]-wrist[:3,:3]@self.origins[-1][:3,3]
        shoulder=self.origins[0][:3,3]+self.origins[1][:3,3]
        max_reach=sum(np.linalg.norm(t[:3,3]) for t in self.origins[2:5])
        fixed_error=max(0.,float(np.linalg.norm(pivot-shoulder)-max_reach))
        def residual(q):
            pose=self.wrist(q)@self.tail
            turn=Rotation.from_matrix(goal[:3,:3].T@pose[:3,:3]).as_rotvec()
            actual_tip=pose[:3,3]+pose[:3,:3]@CANONICAL_TO_WIDOWX.T@self.tip_offset
            return np.r_[actual_tip-np.asarray(tip), .15*turn]
        def jacobian(q):
            pose=np.eye(4)
            mounts=[]
            axes=[]
            for mount,axis,angle in zip(self.origins,self.axes,q):
                pose=pose@mount
                mounts.append(pose[:3,3].copy())
                axes.append(pose[:3,:3]@axis)
                pose=pose@transform(Rotation.from_rotvec(axis*angle).as_matrix(),[0,0,0])
            pose=pose@self.tail
            tcp=pose[:3,3]+pose[:3,:3]@CANONICAL_TO_WIDOWX.T@self.tip_offset
            turn=Rotation.from_matrix(goal[:3,:3].T@pose[:3,:3]).as_rotvec()
            a,b,c=turn
            skew=np.array([[0,-c,b],[c,0,-a],[-b,a,0]])
            angle=np.linalg.norm(turn)
            coeff=1/12 if angle<1e-4 else (1-.5*angle/np.tan(.5*angle))/angle**2
            angular=(np.eye(3)-.5*skew+coeff*skew@skew)@goal[:3,:3].T@np.asarray(axes).T
            return np.vstack((np.cross(axes,tcp-np.asarray(mounts)).T,.15*angular))
        low,high=self.bounds
        # An endpoint solve retains its original seeds. Path solves must also
        # stay on the incoming joint branch, even when another seed converges.
        starts=[np.clip(self.current,low,high),(low+high)/2]
        if seed is not None and not np.array_equal(seed,starts[0]):
            starts.insert(0,np.clip(seed,low,high))
        best=jump=None
        for initial in starts:
            sol=least_squares(residual,initial,jac=jacobian,bounds=self.bounds,max_nfev=60)
            e=residual(sol.x)
            pos=float(np.linalg.norm(e[:3]))
            ang=float(np.linalg.norm(e[3:])/.15)
            rec=dict(joints_rad=sol.x.tolist(),translation_error_m=pos,rotation_error_rad=ang,link=self.link,
                     fixed_orientation_lower_bound_m=fixed_error,
                     status='FEASIBLE' if pos<.005 and ang<.10 else 'UNRESOLVED')
            if rec['status']=='FEASIBLE':
                if seed is None or np.max(abs(sol.x-seed))<=1.25:return rec
                if jump is None:jump=dict(rec,status='UNRESOLVED',branch_jump=True)
            if seed is not None and np.any(sol.active_mask):rec['joint_limit']=True
            if best is None or pos<best['translation_error_m']:best=rec
        return jump or best

    def select(self,positions,yaw,*,max_pitch=np.pi/6,preferred_pitch=0.):
        """Choose a common reachable orientation, minimizing tilt from the requested pose."""
        for pitch in dict.fromkeys([preferred_pitch,0.,max_pitch/2,-max_pitch/2,max_pitch,-max_pitch]):
            if abs(pitch)>max_pitch+1e-8:continue
            checks=[]
            for xyz in positions:
                result=self.solve(xyz,yaw,pitch)
                if result['status']!='FEASIBLE':break
                checks.append(dict(position_m=list(xyz),**result))
            else:return dict(yaw_rad=float(yaw),pitch_rad=float(pitch),kinematics=checks,ik='feasible')
        return None

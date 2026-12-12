"""Condition the frozen GraspGen-X model on the installed WidowX collision URDF."""
from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np
from scipy.spatial import ConvexHull
import trimesh

from ladder_kinematics import origin, transform, CANONICAL_TO_WIDOWX


# Model X is the closing axis, Z points out of the palm. Columns are expressed
# in the public wx250s gripper_link frame (finger travel +Y, approach +X).
URDF_FROM_MODEL = np.array([[0., 0., 1.], [1., 0., 0.], [0., 1., 0.]])


def sweep(fingers):
    """Inner box from the two collision meshes, adapted from the NVIDIA wizard."""
    bounds = sorted([(p.min(axis=0), p.max(axis=0)) for p in fingers],
                    key=lambda pair: pair[0][0])
    lo = np.minimum(bounds[0][0], bounds[1][0])
    hi = np.maximum(bounds[0][1], bounds[1][1])
    lo[0], hi[0] = bounds[0][1][0], bounds[1][0][0]
    if np.any(hi <= lo):
        raise ValueError('finger meshes do not enclose a positive sweep')
    return (hi-lo).tolist(), ((hi+lo)/2).tolist()


class WidowXHand:
    def __init__(self, urdf):
        urdf = Path(urdf)
        xml = ET.parse(urdf).getroot()
        self.meshes = {}
        for fraction in (0., .5, 1.):
            poses = {'gripper_link': np.eye(4)}
            for joint in xml.findall('joint'):
                parent = joint.find('parent').get('link')
                if parent not in poses:
                    continue
                motion = np.eye(4)
                if joint.get('type') == 'prismatic':
                    limits = joint.find('limit')
                    travel = np.interp(fraction, [0, 1], [float(limits.get(k)) for k in ('lower','upper')])
                    axis = np.fromstring(joint.find('axis').get('xyz'), sep=' ')
                    motion[:3,3] = axis * travel
                elif joint.get('type') != 'fixed':
                    raise ValueError('unsupported gripper joint')
                poses[joint.find('child').get('link')] = poses[parent] @ origin(joint) @ motion
            parts = {}
            for link in xml.findall('link'):
                name = link.get('name')
                if name not in poses:
                    continue
                for i, element in enumerate(link.findall('collision')):
                    mesh = element.find('geometry/mesh')
                    if mesh is None:
                        raise ValueError('unresolved gripper collision geometry')
                    shape = trimesh.load(urdf.parent/mesh.get('filename'), force='mesh')
                    vertices = shape.vertices * np.fromstring(mesh.get('scale','1 1 1'),sep=' ')
                    pose = poses[name] @ origin(element)
                    parts[(name, i)] = (vertices @ pose[:3,:3].T + pose[:3,3]) @ URDF_FROM_MODEL
            self.meshes[fraction] = parts
        def finger_box(f):
            return sweep([p for (link,_),p in self.meshes[f].items() if link in ('left_finger_link','right_finger_link')])
        full, ctr = finger_box(1.)
        mid, midctr = finger_box(.5)
        closed, closed_center = finger_box(0.)
        self.closed_extent = np.asarray(closed)
        self.closed_center = np.asarray(closed_center)
        self.descriptor = dict(extents_open=full, offset_open=ctr, extents_mid=mid,
                               offset_mid=midctr, fingertip_depth=ctr[2], gripper_type=0)
        self.hulls = []
        for (name, i), points in self.meshes[1.].items():
            hull = ConvexHull(np.unique(points,axis=0))
            self.hulls.append((name, hull.points[hull.vertices], hull.equations))

        self.vertices = np.concatenate([v for _,v,_ in self.hulls])

        self.symmetry_error_m=self.finger_error()

    def finger_error(self):
        from scipy.spatial import cKDTree
        ctr=np.array(self.descriptor['offset_open'])
        distances=[]
        for parts in self.meshes.values():
            faces=[]
            for name in ('left_finger_link','right_finger_link'):
                pts=np.vstack([v for (link,_),v in parts.items() if link==name])-ctr
                faces.append(pts[np.isclose(abs(pts[:,0]),abs(pts[:,0]).min(),atol=1e-7)])
            a,b=faces
            a=a*[-1.,-1.,1.]
            distances.extend(cKDTree(x).query(y)[0].max() for x,y in ((a,b),(b,a)))
        return float(max(distances))

    def symmetric_pose(self,pose):
        if not self.symmetry_error_m<=.001:return None
        ctr=np.asarray(self.descriptor['offset_open'])
        sym=pose.copy()
        sym[:3,:3]=pose[:3,:3]@np.diag([-1.,-1.,1.])
        sym[:3,3]=pose[:3,3]+(pose[:3,:3]-sym[:3,:3])@ctr
        return sym

    def observed_jaw_support(self, points_model):
        """Check observed material in both opposing finger travel ranges."""
        relative = points_model - self.closed_center
        in_pad = np.all(np.abs(relative[:, 1:]) <= self.closed_extent[1:] / 2, axis=1)
        x = relative[in_pad, 0]
        half_gap = self.closed_extent[0] / 2
        return dict(closed_gap_m=float(self.closed_extent[0]),
                    negative_side_points=int(np.count_nonzero(x <= -half_gap)),
                    positive_side_points=int(np.count_nonzero(x >= half_gap)))

    def tcp(self, base_from_model, kinematics):
        base_from_wrist = base_from_model @ transform(URDF_FROM_MODEL.T, [0,0,0])
        flange = base_from_wrist @ kinematics.tail @ transform(CANONICAL_TO_WIDOWX.T,[0,0,0])
        return flange[:3,3] + flange[:3,:3] @ kinematics.tip_offset, flange[:3,:3]

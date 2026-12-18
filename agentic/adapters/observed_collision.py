"""Sampled swept-volume tests using public depth, measured FK and installed collision meshes."""
from functools import lru_cache
from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np
from scipy.spatial import ConvexHull, cKDTree
from scipy.spatial.transform import Rotation

from ladder_kinematics import NAMES, origin, transform


@lru_cache(maxsize=4)
def robot_meshes(path,visual_only=False):
    root=ET.parse(path).getroot()
    joints=root.findall('joint')
    meshes={}
    for link in root.findall('link'):
        if bool(link.findall('collision'))==visual_only:continue
        triangles=[]
        for collision in link.findall('collision'):
            mesh=collision.find('geometry/mesh')
            if mesh is None:raise ValueError('unsupported_robot_collision_geometry')
            file=Path(path).parent/mesh.get('filename')
            data=file.read_bytes()
            n=int.from_bytes(data[80:84],'little')
            if len(data)!=84+50*n:raise ValueError('unsupported_robot_mesh')
            dtype=np.dtype([('normal','<f4',3),('v','<f4',(3,3)),('tag','<u2')])
            vertices=np.frombuffer(data,offset=84,dtype=dtype,count=n)['v']*np.fromstring(mesh.get('scale','1 1 1'),sep=' ')
            mount=origin(collision)
            triangles.extend(vertices@mount[:3,:3].T+mount[:3,3])
        tri=np.asarray(triangles,dtype=float).reshape(-1,3,3)
        points=tri.reshape(-1,3)
        # Samples lie on actual triangles, never on the convex hull used for conservative occupancy.
        samples=[points]
        for visual in link.findall('visual'):
            mesh=visual.find('geometry/mesh')
            if mesh is None:continue
            visual_file=Path(path).parent/mesh.get('filename')
            if visual_file.suffix.lower()!='.obj':continue
            vertices=[];indices=[]
            with visual_file.open(errors='replace') as obj:
                for line in obj:
                    if line.startswith('v '):vertices.append([float(x) for x in line.split()[1:4]])
                    if line.startswith('f '):
                        face=[int(x.split('/')[0])-1 for x in line.split()[1:]]
                        indices.extend((face[0],face[k],face[k+1]) for k in range(1,len(face)-1))
            if indices:
                pose=origin(visual)
                v=np.array(vertices)*np.fromstring(mesh.get('scale','1 1 1'),sep=' ')
                vt=(v@pose[:3,:3].T+pose[:3,3])[indices,:]
                tri=np.concatenate((tri,vt))

        if not len(tri):continue
        longest=np.max(np.linalg.norm(tri-np.roll(tri,1,axis=1),axis=2),axis=1)
        spacing=.00075 if visual_only else .003
        divisions=np.maximum(1,np.ceil(longest/spacing).astype(int))
        for count in np.unique(divisions):
            faces=tri[divisions==count]
            weights=np.asarray([(a/count,b/count,1-(a+b)/count) for a in range(count+1) for b in range(count+1-a)])
            samples.append(np.einsum('ik,fkj->fij',weights,faces).reshape(-1,3))
        if visual_only:
            meshes[link.get('name')]=cKDTree(np.vstack(samples))
            continue
        hull=ConvexHull(points)
        vertices=points[hull.vertices]
        meshes[link.get('name')]=(vertices,np.unique(np.round(hull.equations,6),axis=0),cKDTree(np.vstack(samples)))
    adjacent={frozenset([j.find('parent').get('link'),j.find('child').get('link')]) for j in joints}
    srdf=Path(path).with_suffix('.srdf')
    if srdf.exists():
        adjacent.update(frozenset([p.get('link1'),p.get('link2')]) for p in ET.parse(srdf).getroot().findall('disable_collisions'))
    return joints,meshes,adjacent


class ObservedCollision:
    def __init__(self,path,model,scene,object_points,*,protected=None):
        self.joints,self.meshes,self.disabled=robot_meshes(path)
        self.model=model
        points=scene.points
        points=points[(np.linalg.norm(points[:,:2],axis=1)<.65)&(points[:,2]>-.025)&(points[:,2]<.65)]
        # Grip-scoped inputs are already partitioned. Keep every remaining return,
        # including a different object's point sharing the same voxel.
        exact=getattr(scene,'exact_obstacles',False)
        if not exact:
            _,idx=np.unique(np.floor(points/.0025).astype(int),axis=0,return_index=True)
            points=points[idx]
        moving=np.zeros(len(points),dtype=bool)
        ids=cKDTree(points)
        self.removed={}
        for link,pose in self.poses(model.current,model.opening_fraction or 0.).items():
            # The jaw opening is not present in all archived joint measurements.
            if link not in self.meshes or ('finger' in link and model.opening_fraction is None):continue
            vert,_,surface=self.meshes[link]
            rad=np.linalg.norm(vert,axis=1).max()+.005
            near=np.asarray(ids.query_ball_point(pose[:3,3],rad),dtype=int)
            if not len(near):continue
            local=(points[near]-pose[:3,3])@pose[:3,:3]
            match=surface.query(local,distance_upper_bound=.003)[0]<.003
            moving[near[match]]=True
            self.removed[link]=int(match.sum())
        target=cKDTree(object_points).query(points,distance_upper_bound=.003)[0]<.003
        if protected is not None and model.opening_fraction is not None:
            # A visible attachment sharing another link's collision hull has
            # no collision mesh of its own. Match only the measured surface
            # at capture FK, never the interior of that hull or a scene mask.
            captured=self.poses(model.current,model.opening_fraction)
            claimed=cKDTree(protected).query(points,distance_upper_bound=1e-7)[0]<1e-7
            if exact:moving &= ~claimed
            for name,surface in robot_meshes(path,visual_only=True)[1].items():
                pose=captured[name]
                local=(points-pose[:3,3])@pose[:3,:3]
                hit=surface.query(local,distance_upper_bound=.001)[0]<.001
                extra=hit & ~claimed & ~target & ~moving
                moving|=extra
                self.removed[name]=int(extra.sum())
        self.self_points=points[moving&~target]
        self.points=points[~moving&~target]
        self.tree=cKDTree(self.points)

    def poses(self,q,opening):
        poses={}
        for j in self.joints:
            parent=j.find('parent').get('link'); child=j.find('child').get('link')
            if parent not in poses:poses[parent]=np.eye(4)
            step=origin(j); name=j.get('name')
            axis=j.find('axis')
            if name in NAMES:
                step=step@transform(Rotation.from_rotvec(np.fromstring(axis.get('xyz'),sep=' ')*q[NAMES.index(name)]).as_matrix(),[0,0,0])
            elif j.get('type')=='prismatic':
                lim=j.find('limit');distance=float(lim.get('lower'))+opening*(float(lim.get('upper'))-float(lim.get('lower')))
                step[:3,3]+=step[:3,:3]@np.fromstring(axis.get('xyz'),sep=' ')*distance
            poses[child]=poses[parent]@step
        return poses

    def arm_clear(self,q,opening):
        shapes=[]
        for link,pose in self.poses(q,opening).items():
            if link not in self.meshes:continue
            vertices,planes,_=self.meshes[link]
            world=vertices@pose[:3,:3].T+pose[:3,3]
            lo,hi=world.min(axis=0),world.max(axis=0)
            shapes.append((link,world,lo,hi,pose,planes))
            if link in ('base_link','shoulder_link'):continue
            mid=(lo+hi)/2
            ix=self.tree.query_ball_point(mid,np.linalg.norm(hi-mid)+.004)
            if not ix:continue
            local=(self.points[ix]-pose[:3,3])@pose[:3,:3]
            local=local[np.all((local>=vertices.min(axis=0)-.004)&(local<=vertices.max(axis=0)+.004),axis=1)]
            if not len(local):continue
            hits=np.all(local@planes[:,:3].T+planes[:,3]<=.003,axis=1)
            if np.any(hits):
                # Optional diagnostics on a rejected checked segment only.
                audit=getattr(self,'blocker_audit',None)
                if audit is not None and not audit:
                    # Distance to sampled surface at the checked pose, not a
                    # penetration depth or proof that a point belongs to us.
                    distance=self.meshes[link][2].query(local[hits])[0]
                    audit.update(link=link,point_count=int(hits.sum()),margin_m=.003,
                                 median_surface_distance_m=float(np.median(distance)),
                                 max_surface_distance_m=float(distance.max()))
                return False
        for i,(name,v,lo,hi,pose,planes) in enumerate(shapes):
            for other,w,low,high,p,eq in shapes[:i]:
                if frozenset((name,other)) in self.disabled or np.any(lo>high) or np.any(low>hi):continue
                def separated(points,t,h):
                    local=(points-t[:3,3])@t[:3,:3]
                    return np.any(np.all(local@h[:,:3].T+h[:,3]>.001,axis=0))
                if not separated(v,p,eq) and not separated(w,pose,planes):return False
        return True

    def payload_clear(self,center,rotation,local_bounds,margin,support=None):
        lo,hi=local_bounds
        radius=max(np.linalg.norm(lo),np.linalg.norm(hi))+.01
        idx=self.tree.query_ball_point(center,radius)
        if not idx:return True
        local=(self.points[idx]-center)@rotation
        hit=np.all((local>=lo-margin)&(local<=hi+margin),axis=1)
        if not hit.any():return True
        if support is None:return False
        # Only the underside may contact observed support. Other surfaces stay obstacles.
        return bool(np.all(local[hit,2]<=lo[2]+margin) and
                    np.all(support.query(self.points[np.asarray(idx)[hit]])[0]<.003))

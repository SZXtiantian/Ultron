"""Frozen NVIDIA diffusion and discriminator under the native grasp.plan operation."""
import contextlib
import json
import os
from collections import Counter
from pathlib import Path
import sys
import time
import uuid

import cv2
import numpy as np
from scipy.spatial.transform import Rotation
from graspgenx_hand import WidowXHand
from grasp_feedback import features, learned_offset, load_weights
from instance_geometry import detection
from ladder_kinematics import WidowXModel
from rgbd_evidence import load_frame


def observed_collision(hand, pose, environment, support, travel, margin=.001):
    """Test the swept open hand against the local support plane and measured obstacles."""
    rotation, origin = pose[:3,:3], pose[:3,3]
    local = (environment-origin) @ rotation
    for name, vertices, equations in hand.hulls:
        if (vertices @ rotation[2] + origin[2]).min() < support:
            return 'support_collision'
        lower, upper = vertices.min(axis=0)-max(0.,margin), vertices.max(axis=0)+max(0.,margin)
        lower[2] -= travel
        subset=local[np.all((local >= lower) & (local <= upper),axis=1)]
        if not len(subset):
            continue
        # A point intersects the linearly swept convex link when the interval
        # of admissible offsets along tool Z is nonempty across all halfspaces.
        normal, offset = equations[:,:3], equations[:,3]
        signed = subset @ normal.T + offset - margin
        nz = normal[:,2]
        fixed = np.abs(nz)<1e-8
        possible = np.all(signed[:,fixed]<=0.,axis=1)
        lo = np.maximum(0., (-signed[:,nz< -1e-8]/nz[nz< -1e-8]).max(axis=1,initial=-np.inf))
        hi = np.minimum(travel, (-signed[:,nz>1e-8]/nz[nz>1e-8]).min(axis=1,initial=np.inf))
        if np.any(possible & (lo<=hi)):
            return 'observed_obstacle_collision'
    return None


def pose_distance(a,b):
    a,b=np.asarray(a),np.asarray(b)
    normal_angle=np.arccos(np.clip(a[:3,2]@b[:3,2],-1.,1.))
    jaw_angle=np.arccos(np.clip(abs(a[:3,0]@b[:3,0]),0.,1.))
    return float(max(normal_angle,jaw_angle))


class Planner:
    def __init__(self,root,urdf):
        self.root=root
        os.environ['GRASPGENX_CHECKPOINT_DIR']=str(root/'weights')
        os.environ['GRASPGENX_GRIPPER_CFG_DIR']=str(root)
        sys.path.insert(0,str(root/'src'))
        from graspgenx.grasp_server import GraspGenXSampler
        from graspgenx.utils.checkpoint_io import load_model_cfg
        self.hand=WidowXHand(urdf)
        release=root/'weights/release'
        cfg=load_model_cfg(release/'gen',release/'dis')
        self.sampler=GraspGenXSampler.from_sweep_volume(cfg,self.hand.descriptor)
        self.urdf=urdf

    def propose(self,store,args):
        frame=store/args['before']
        shape,info=detection(store,frame.name,args['instance_id'])
        if info['frame_id']!='base' or info['observation_id']!=frame.name:
            raise ValueError('expected calibrated base-frame instance')
        _,xyz=load_frame(frame)
        mask=cv2.imread(str(store/info['mask_ref']),0)
        outside=xyz[np.isfinite(xyz).all(axis=2)&(mask==0)]
        radius=np.linalg.norm(shape.extent_m)/2+.24
        outside=outside[np.linalg.norm(outside-shape.center_m,axis=1)<radius]
        stamp=json.loads((frame/'metadata.json').read_text())
        from instance_geometry import confirm_recovery_pose
        confirm_recovery_pose(stamp,args.get('_measured_recovery_pose'))
        ik=WidowXModel(self.urdf,stamp['proprioception'])
        cloud=np.asarray(shape.points_m,dtype='float32')
        # The release sampler handles centering and restores the input frame.
        start=time.monotonic()
        raw,scores=self.sampler.run_inference_batch([cloud],self.sampler,num_grasps=512,topk_num_grasps=512)[0]
        poses=raw.cpu().numpy().astype(float)
        scores=scores.cpu().numpy()
        inference_s=time.monotonic()-start
        # Preserve all proposals, including rejected ones, with observation-owned provenance.
        trial=uuid.uuid4().hex
        folder=frame/('grasp-'+trial)
        folder.mkdir(mode=0o700)
        np.savez_compressed(folder/'proposals.npz',base_from_model=poses,confidence=scores)
        key=lambda name: str((folder/name).relative_to(store))
        old=[r for r in args.get('_rejected',[]) if r.get('object_id')==info['object_id']]
        # Map prior contact into today's base frame only for pose-consistent RGB-D reidentification.
        # A large or ambiguous pose change retains the failure receipt without penalizing a new contact.
        mapped=[]
        for prior in old:
            if prior.get('observed_center_m') is None or prior.get('axis_yaw_rad') is None:continue
            displacement=np.asarray(info['center_m'])-np.asarray(prior['observed_center_m'])
            yaw_delta=np.arctan2(np.sin(info['yaw_rad']-prior['axis_yaw_rad']),np.cos(info['yaw_rad']-prior['axis_yaw_rad']))
            if abs(yaw_delta)>.12:continue
            rotation=Rotation.from_euler('z',yaw_delta).as_matrix()
            offset=np.asarray(info['center_m'])-rotation@np.asarray(prior['observed_center_m'])
            if np.linalg.norm(displacement)>.012:
                # A stable ID permits comparison. Require two-sided surface agreement before transferring a contact.
                from scipy.spatial import cKDTree
                ref=prior.get('point_cloud_ref')
                if not ref or store.resolve() not in (store/ref).resolve().parents:continue
                previous=np.load(store/ref,allow_pickle=False)[::3]@rotation.T+offset
                current=shape.points_m[::3]
                if not len(previous) or not len(current):continue
                a=cKDTree(previous).query(current)[0];b=cKDTree(current).query(previous)[0]
                if max(np.quantile(a,.9),np.quantile(b,.9))>.005:continue
            transform=np.eye(4);transform[:3,:3]=rotation;transform[:3,3]=offset
            mapped.append({**prior,'position_m':(rotation@np.asarray(prior['position_m'])+offset).tolist(),
                           'model_pose':(transform@np.asarray(prior['model_pose'])).tolist() if prior.get('model_pose') is not None else None})
        old=mapped
        mode=args.get('_adaptation','zero')
        selected=[]
        rejected=Counter()
        axis=np.array([np.cos(shape.yaw_rad),np.sin(shape.yaw_rad)])
        measured=[]
        for i,pose in enumerate(poses):
            tip,rot=self.hand.tcp(pose,ik)
            vector=features(cloud,tip,pose[:3,0],info['support_z_m'],self.hand.descriptor['extents_open'][0])
            measured.append((tip,rot,vector))
        ranking=np.log(np.clip(scores,1e-6,1.-1e-6)/np.clip(1.-scores,1e-6,1.))
        if mode=='learned':
            weights=load_weights(self.root)
            ranking=ranking+np.array([learned_offset(v,weights) for _,_,v in measured])
        if mode in ('feedback','learned'):
            for prior in old:
                if prior.get('features') is None or prior.get('model_pose') is None:continue
                delta=np.asarray([v for _,_,v in measured])-prior['features']
                similarity=np.exp(-np.sum((delta/[.20,.3,.25,.2])**2,axis=1)/2)
                angle=np.asarray([pose_distance(p,prior['model_pose']) for p in poses])
                ranking=ranking-2.*similarity*np.exp(-.5*(angle/.35)**2)
        status=[None]*len(poses)
        for i in np.argsort(-ranking,kind='stable'):
            i=int(i)
            if len(selected)>=args.get('top_k',3):
                status[i]='beyond_top_k'
                rejected['beyond_top_k']+=1
                continue
            pose=poses[i]
            direction=pose[:3,2]
            tip,rot,vector=measured[i]
            # Only tabletop approaches from the observed half-space can be checked.
            reason='approach_from_below_support' if direction[2]>=0 else None
            inspect=tip+np.array([0.,0.,.075])
            approach=tip-.075*direction
            if not reason:
                reason=observed_collision(self.hand,pose,outside,info['support_z_m'],.075)
            if not reason and observed_collision(self.hand,pose,cloud,info['support_z_m'],.075,margin=-.001):
                reason='target_intersects_open_link'
            centre=self.hand.descriptor['offset_open']
            extents=np.asarray(self.hand.descriptor['extents_open'])
            local=(cloud-pose[:3,3])@pose[:3,:3]-centre
            inside=local[np.all(abs(local)<extents/2,axis=1)]
            if not reason and len(inside)<3:
                reason='target_not_in_jaw_sweep'
            jaw_support=self.hand.observed_jaw_support(inside+centre)
            if not reason and min(jaw_support['negative_side_points'],jaw_support['positive_side_points']) < 3:
                reason='insufficient_observed_opposing_jaw_support'
            if not reason and mode in ('feedback','learned'):
                for prior in old:
                    if (np.linalg.norm(tip-prior['position_m'])<.008 and prior.get('model_pose') is not None
                            and pose_distance(pose,prior['model_pose'])<.25):
                        reason='previously_failed_contact'
                        break
            if not reason:
                if any(np.linalg.norm(tip-c['position_m'])<.005 and pose_distance(pose,c['model_pose'])<.22 for c in selected):
                    reason='similar_to_higher_ranked_candidate'
            if not reason:
                checks=[]
                for pt in (approach,tip,inspect):
                    check=ik.solve_rotation(pt,rot)
                    if check['status']!='FEASIBLE':
                        reason='unreachable'
                        break
                    checks.append(check)
            if reason:
                rejected[reason]+=1
                status[i]=reason
                continue
            width=float(np.ptp(inside[:,0]))
            fill=np.clip(width/extents[0],0.,1.)
            control=dict(opening=0.)
            if mode!='zero':
                control.update(settle_steps=int(np.ceil(5+3*(1-fill))),speed_scale=round(float(.45+.35*fill),3))
            selected.append(dict(position_m=tip.tolist(),orientation_xyzw=Rotation.from_matrix(rot).as_quat().tolist(),
                model_pose=pose.tolist(),candidate_id=trial+'-'+str(i),sample_index=i,confidence=float(scores[i]),
                approach_m=approach.tolist(),inspection_m=inspect.tolist(),kinematics=checks,ik='feasible',
                width_m=width,jaw_support=jaw_support,axis_fraction=float((tip[:2]-shape.center_m[:2])@axis/max(.001,shape.extent_m[0])),
                features=vector,rank_score=float(ranking[i]),control=control))
            status[i]='selected'
        data=dict(status='PASS' if selected else 'UNKNOWN',reason='qualified_candidates' if selected else 'no_executable_sample',
                  candidates=selected,method='graspgenx',instance_id=info['instance_id'],object_id=info['object_id'],
                  observation_id=info['observation_id'],frame_id='base',point_cloud_ref=info['point_cloud_ref'],
                  proposals_ref=key('proposals.npz'),audit_ref=key('plan.json'),inference_s=inference_s,
                  samples=len(poses),rejected=dict(rejected),adaptation=mode)
        if args.get('_feedback_operation'):
            data['recovery_operation']=args['_feedback_operation']
        if selected:
            data.update(selected[0])
        if args.get('destination_id') and selected:
            from instance_geometry import Scene
            from transfer_planning import complete_plans
            data=complete_plans(store,args,info,shape,Scene(xyz),ik,stamp,data)
        (folder/'plan.json').write_text(json.dumps(dict(result=data,outcomes=status,descriptor=self.hand.descriptor,
            excluded_from_previous_attempts=old,features=[v for _,_,v in measured],
            ranking=ranking.tolist(),public_camera_metadata=str(frame/'metadata.json'))))
        return data


def main(store,root):
    planner=None
    for line in sys.stdin:
        try:
            args=json.loads(line)
            with contextlib.redirect_stdout(sys.stderr):
                if planner is None:
                    planner=Planner(root,args['_urdf'])
                    if args.get('_seed') is not None:
                        import torch
                        torch.manual_seed(int(args['_seed']))
                        np.random.seed(int(args['_seed']))
                data=planner.propose(store,args)
        except (ValueError,KeyError,OSError,RuntimeError,TypeError,ImportError) as exc:
            data=dict(status='UNKNOWN',reason=str(exc),candidates=[],method='graspgenx')
        print(json.dumps(data,allow_nan=False),flush=True)


if __name__=='__main__':
    main(*map(Path,sys.argv[1:]))

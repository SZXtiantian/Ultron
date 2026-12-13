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
    # Exact broad phase: the linear swept polytope is contained by the
    # union AABB of its start/end vertices. Z-index includes points at both boundaries.
    points = hand.vertices @ rotation.T + origin
    lo, hi = points.min(axis=0), points.max(axis=0)
    if lo[2] < support:
        return 'support_collision'
    shift = -travel*rotation[:,2]
    # A margin is applied to each local AABB axis below. Project that enlargement too.
    pad = np.abs(rotation).sum(axis=1)*max(margin,0.) + 1e-7
    lo,hi = lo+np.minimum(0.,shift)-pad, hi+np.maximum(0.,shift)+pad
    if isinstance(environment,tuple):
        environment,z = environment
        environment=environment[np.searchsorted(z,lo[2]):np.searchsorted(z,hi[2],side='right')]
    environment=environment[np.all((environment>=lo)&(environment<=hi),axis=1)]
    if not len(environment):
        return None
    local = (environment-origin) @ rotation
    for name, vertices, equations in hand.hulls:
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


def paired_poses(hand, poses):
    """Index all existing tool poses before adding any missing half turns."""
    # The hand checks both finger faces and rotates about the pad centre.
    # Round only to absorb floating point cancellation on the inverse turn.
    def key(p):
        return tuple(np.round(p[:3].ravel(), 9))
    known = {key(p): i for i,p in enumerate(poses)}
    sites = list(range(len(poses)))
    extra, parents = [], []
    for i, pose in enumerate(poses):
        alternate = hand.symmetric_pose(pose)
        if alternate is None:
            continue
        k = key(alternate)
        if k not in known:
            known[k] = len(sites)
            extra.append(alternate)
            parents.append(i)
            sites.append(i)
        j = known[k]
        sites[i] = sites[j] = min(sites[i], sites[j])
    return extra, parents, sites


def distinct_seed(candidate,failed):
    if candidate['variant_id']==failed['variant_id']:return False
    if abs(candidate['depth_delta_m']-failed['depth_delta_m'])>=.002:return True
    return (len(candidate['faces'])==len(failed['faces'])==2 and
            all(np.linalg.norm(np.subtract(a['point_m'],b['point_m']))>=.002
                for a,b in zip(candidate['faces'],failed['faces'])))


def authorized_seeds(store,context):
    # The admission service builds this private context from its own operation journal.
    path=store/context['audit']
    if (path.resolve()!=path or path.parent.parent!=store/context['before'] or
        not path.parent.name.startswith('grasp-') or path.name!='plan.json'):return []
    audit=json.loads(path.read_bytes())
    result=audit['result']
    if (result['status']!='PASS' or result['observation_id']!=context['before']
            or result['candidate_id']!=context['previous_candidate_id']):return []
    failed=next((r for r in result['candidates'] if r['variant_id']==context['variant_id']
                 and r['candidate_id']==context['previous_candidate_id'] and r['family_id']==context['family_id']),None)
    if not failed:return []
    seen=set()
    pool=[]
    for row in audit['depth_search']:
        key=row['variant_id']
        if (key in seen or row['family_id']!=failed['family_id'] or not row['valid']
                or not distinct_seed(row,failed)):continue
        seen.add(key)
        pool.append((row,failed))
    return pool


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
        recovery=args.get('_fast')
        if recovery:
            try:
                pool=authorized_seeds(store,recovery)
            except (ValueError,OSError,KeyError,TypeError):
                pool=[]
            if pool:
                result=self._propose(store,args,pool)
                if result['status']=='PASS':return result
                # Retain the unsuccessful replay, but never reuse its operation plan.
                args=dict(args,_cached_rejection=result.get('audit_ref'))
        return self._propose(store,args,None)

    def _propose(self,store,args,pool):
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
        # One frozen draw per planning request. All further proposals have analytic provenance.
        if pool:
            poses=np.asarray([v['model_pose'] for v,_ in pool],dtype=float)
            scores=np.asarray([v['model_confidence'] for v,_ in pool])
        else:
            raw,scores=self.sampler.run_inference_batch([cloud],self.sampler,num_grasps=512,topk_num_grasps=512)[0]
            poses=raw.cpu().numpy().astype(float)
            scores=scores.cpu().numpy()
        inference_s=0. if pool else time.monotonic()-start
        # Preserve all proposals, including rejected ones, with observation-owned provenance.
        trial=uuid.uuid4().hex
        folder=frame/('grasp-'+trial)
        folder.mkdir(mode=0o700)
        np.savez_compressed(folder/'proposals.npz',base_from_model=poses,confidence=scores)
        planning_start=time.monotonic()
        from contact_quality import ContactFrame, refine_draw, pad_depth
        context=ContactFrame(self.hand,cloud,outside,info['support_z_m'],observed_collision)
        indexed=context.indexed
        original_count=len(poses)
        if pool:
            from contact_quality import nominal_contact_quality
            retained=[]
            for (prior,failed),p in zip(pool,poses):
                row=dict(prior)
                row.update(nominal_contact_quality(self.hand,p,cloud,context.normals,context,
                                                  info['support_z_m'],context.error))
                row.update(stage='cache_recheck',nominal_quality=row['Q'],retained=False)
                context.audit.append(row)
                if row['valid'] and distinct_seed(row,failed):
                    retained.append(row)
            retained=sorted(retained,key=lambda r:-r['Q'])[:3]
            for row in retained:row['retained']=True
            if not retained:
                return dict(status='UNKNOWN',reason='no_valid_local_depth',candidates=[])
        else:
            retained=refine_draw(self.hand,poses,scores,cloud,context,info['support_z_m'],observed_collision)
        # Both anchor roles survive search, but identical poses need one physical check.
        roles={'cache_recheck':0,'original':0,'analytic':1,'coarse':2,'fine':2}
        seeds=[]
        seen=set()
        for v in sorted(retained,key=lambda r:roles[r['stage']]):
            if v['variant_id'] not in seen:
                seeds.append(v)
                seen.add(v['variant_id'])
        sample_ids=[v['parent_sample_index'] for v in seeds]
        proposals=np.asarray([v['proposal_pose'] for v in seeds])
        poses=np.array([v['model_pose'] for v in seeds])
        scores=np.array([v['model_confidence'] for v in seeds]) if pool else scores[sample_ids]
        from instance_geometry import Scene
        from ladder_geometry import grasp_sections
        scene=Scene(xyz)
        # Independent top-down cross-sections. Both directions are generated from
        # the measured object axis, never by flipping a pretrained pose in place.
        sections=[] if pool else grasp_sections(shape,info['support_z_m'],self.hand.descriptor['extents_open'][0],
                                scene.points,samples=9)
        supplements=[]
        for section in sections[:4]:
            for sign in (1,-1):
                x=sign*np.array([-np.sin(shape.yaw_rad),np.cos(shape.yaw_rad),0.])
                z=np.array([0.,0.,-1.])
                pose=np.eye(4)
                pose[:3,:3]=np.column_stack([x,np.cross(z,x),z])
                pose[:3,3]=np.asarray(section['position_m'])-self.hand.tcp(pose,ik)[0]
                supplements.append((section,pad_depth(self.hand,pose,cloud,info['support_z_m'])))
        sampled=len(poses)
        if supplements:
            poses=np.concatenate([poses,np.array([p for _,p in supplements])])
            proposals=np.concatenate([proposals,poses[sampled:]])
            sample_ids.extend([None]*len(supplements))
            scores=np.r_[scores,[s['score'] for s,_ in supplements]]
        # Preserve the original draw and indices. Each extra pose enters the
        # same TCP conversion, collision, IK, contact and route checks below.
        from contact_quality import pose_id
        extra, parents, sites = paired_poses(self.hand, poses)
        provenance_by_index = dict(enumerate(seeds))
        if extra:
            for i,(parent,pose) in enumerate(zip(parents,extra), len(poses)):
                if parent < sampled:
                    seed=seeds[parent]
                    provenance_by_index[i]=dict(seed,variant_id=pose_id(pose,seed['family_id']))
                sample_ids.append(sample_ids[parent])
            proposals=np.concatenate([proposals,[self.hand.symmetric_pose(proposals[i]) for i in parents]])
            scores=np.r_[scores,scores[parents]]
            poses=np.concatenate([poses,extra])
        is_model=np.array([idx is not None for idx in sample_ids],dtype=bool)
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
        from contact_quality import robustness, approach_path, TCP_M, surface_normals, contact_pair
        from observed_collision import ObservedCollision
        collision=ObservedCollision(self.urdf,ik,scene,cloud)
        error,normals=context.error,context.normals
        timings={'proposal_preparation':time.monotonic()-planning_start}
        limit=args.get('top_k',3)
        status=[None]*len(poses)
        survivors=[]
        indices=np.flatnonzero(is_model)
        for i in [*indices[np.argsort(-ranking[indices],kind='stable')], *np.flatnonzero(~is_model)]:
            i=int(i)
            pose=poses[i]
            direction=pose[:3,2]
            tip,rot,vector=measured[i]
            # Only tabletop approaches from the observed half-space can be checked.
            reason='approach_from_below_support' if direction[2]>=0 else None
            inspect=tip+np.array([0.,0.,.075])
            approach=tip-.075*direction
            if not reason:
                reason=observed_collision(self.hand,pose,indexed,info['support_z_m'],.075)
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
            if not reason and not pool and mode in ('feedback','learned'):
                for prior in old:
                    if (np.linalg.norm(tip-prior['position_m'])<.008 and prior.get('model_pose') is not None
                            and abs(tip[2]-prior['position_m'][2])<max(error,2*TCP_M)
                            and pose_distance(pose,prior['model_pose'])<.25):
                        reason='previously_failed_contact'
                        break
            if reason:
                status[i]=reason
                rejected[reason]+=1
                continue
            survivors.append((i,approach,tip,inspect,rot,inside,jaw_support))
        timings['geometry']=time.monotonic()-planning_start-sum(timings.values())
        pairs={}
        from contact_quality import batch_ik
        for i,app,tip,lift,rot,inside,jaw in survivors:
            pairs[i]=contact_pair(cloud,normals,poses[i],self.hand)
        # Simultaneously solve the three endpoint targets for all geometric survivors.
        batch=batch_ik(ik,[(point,rot) for _,app,tip,lift,rot,_,_ in survivors for point in (app,tip,lift)])
        timings['contact_and_ik']=time.monotonic()-planning_start-sum(timings.values())
        from contact_quality import nominal_contact_quality,robust_contact_quality
        evaluated={}
        feasible=[]
        for j,job in enumerate(survivors):
            i=job[0]
            if any(c['status']!='FEASIBLE' for c in batch[3*j:3*j+3]):
                status[i]='unreachable'
                rejected['unreachable']+=1
                continue
            args_q=(self.hand,poses[i],cloud,normals,context,info['support_z_m'],error)
            nominal=nominal_contact_quality(*args_q)
            robust=robust_contact_quality(*args_q)
            evaluated[i]=dict(robust,**{k:nominal[k] for k in ('Q','E','A','N','G')})
            feasible.append((j,job))
        # Failed perturbations contribute zero. Admission is still decided by C0.
        from transfer_planning import contact_rank_key
        def rank_key(item):
            i=item[1][0]
            return contact_rank_key(dict(reliability_score=evaluated[i]['reliability_score'], E=evaluated[i]['E'],
                                         model_confidence=float(scores[i]) if is_model[i] else 0.,
                                         candidate_id=trial+'-'+str(i)))
        feasible.sort(key=rank_key)
        selected_sites=set()
        motion_audit={}
        for j,(i,approach,tip,inspect,rot,inside,jaw_support) in feasible:
            pose=poses[i]
            direction=pose[:3,2]
            vector=measured[i][2]
            checks=batch[3*j:3*j+3]
            reason=None
            if sites[i] not in selected_sites and any((not is_model[i] or sample_ids[i]!=c['sample_index']) and np.linalg.norm(tip-c['position_m'])<.005
                     and abs(tip[2]-c['position_m'][2])<2*TCP_M
                     and pose_distance(pose,c['model_pose'])<.22 for c in selected):
                reason='similar_to_higher_ranked_candidate'
            elif sites[i] not in selected_sites and len(selected_sites)>=max(16,limit) and is_model[i]:
                reason='outside_path_beam'
            if not reason:
                quality=robustness(self.hand,pose,cloud,outside,info['support_z_m'],error)
                if quality is None:reason='unconfirmed_pad_clearance_or_overlap'
                else:
                    audit=motion_audit[trial+'-'+str(i)]={}
                    path=approach_path(ik,collision,stamp,approach,tip,inspect,rot,audit,
                                       alternatives=bool(args.get('destination_id')))
                    if not path:reason='approach_or_lift_path'
            if reason:
                rejected[reason]+=1
                status[i]=reason
                continue
            audit['mode']=path['mode']
            quality.update(pairs[i])
            quality.update(evaluated[i])
            width=float(np.ptp(inside[:,0]))
            control=dict(opening=0.,speed_scale=1.,settle_steps=3)
            provenance={}
            selected_sites.add(sites[i])
            if is_model[i]:
                provenance={k:provenance_by_index[i][k] for k in ('family_id','variant_id','parent_sample_index',
                            'depth_delta_m','refinement_axis','stage','model_confidence')}
            if 'via' in path:provenance['approach_via']=path['via']
            selected.append(dict(**provenance,robustness=quality,
                reliability_score=quality['reliability_score'],E=quality['E'],faces=quality['faces'],depth_resolution_m=max(error,2*TCP_M),
                position_m=tip.tolist(),orientation_xyzw=Rotation.from_matrix(rot).as_quat().tolist(),
                model_pose=pose.tolist(),source='graspgenx' if is_model[i] else 'geometry',proposal_pose=proposals[i].tolist(),
                approach_direction=direction.tolist(),closing_direction=pose[:3,0].tolist(),
                insertion_delta_z_m=float(pose[2,3]-proposals[i,2,3]),required_opening_m=width,
                depth_m=float(max(0.,extents[2]/2-np.quantile(inside[:,2],.10))),
                candidate_id=trial+'-'+str(i),sample_index=sample_ids[i],confidence=float(scores[i]) if is_model[i] else None,
                contact_site=sites[i],half_turn_generated=i>=len(poses)-len(extra),
                geometry_score=None if is_model[i] else float(scores[i]),
                approach_m=approach.tolist(),inspection_m=inspect.tolist(),kinematics=checks,ik='feasible',
                width_m=width,jaw_support=jaw_support,axis_fraction=float((tip[:2]-shape.center_m[:2])@axis/max(.001,shape.extent_m[0])),
                features=vector,rank_score=float(ranking[i]),control=control))
            status[i]='selected'
        timings['path_and_perturbation']=time.monotonic()-planning_start-sum(timings.values())
        selected.sort(key=contact_rank_key)
        contact_order=[c['candidate_id'] for c in selected]
        # A local top-k may miss the only reachable release. Search a bounded extra beam.
        if not args.get('destination_id'):
            from transfer_planning import prefer_short_turn
            start=Rotation.from_matrix(np.asarray(stamp['proprioception']['flange_pose_base'])[:3,:3])
            selected=prefer_short_turn(selected,lambda c:c,start)[:limit]
        else:
            # Keep the original beam in contact sites, including quality ties.
            # Never trim one wrist direction before the full transfer checks.
            beam=set()
            boundary=None
            for c in selected:
                quality=(c['reliability_score'],c['E'])
                if len(beam)>=max(9,limit) and quality!=boundary:break
                beam.add(c['contact_site'])
                boundary=quality
            selected=[c for c in selected if c['contact_site'] in beam]
        data=dict(status='PASS' if selected else 'UNKNOWN',reason='qualified_candidates' if selected else 'no_executable_sample',
                  candidates=selected,method='graspgenx',instance_id=info['instance_id'],object_id=info['object_id'],
                  observation_id=info['observation_id'],frame_id='base',point_cloud_ref=info['point_cloud_ref'],
                  proposals_ref=key('proposals.npz'),audit_ref=key('plan.json'),inference_s=inference_s,
                  samples=original_count,inference_batches=0 if pool else 1,evaluated_poses=len(poses),rejected=dict(rejected),adaptation=mode)
        if args.get('_feedback_operation'):
            data['recovery_operation']=args['_feedback_operation']
        if selected:
            data.update(selected[0])
        if args.get('destination_id') and selected:
            from transfer_planning import complete_plans
            data=complete_plans(store,args,info,shape,scene,ik,stamp,data,motion_audit=motion_audit)
        timings['transfer']=time.monotonic()-planning_start-sum(timings.values())
        # Preserve provenance and pre-transfer rejection reasons even if no complete route fits.
        data.setdefault('rejected',dict(rejected))
        if args.get('_feedback_operation'):
            data['recovery_operation']=args['_feedback_operation']
        audit=dict(motion=motion_audit,symmetry_error_m=self.hand.symmetry_error_m,contact_sites=sites,
                   extra_pose_parents=parents,contact_order=contact_order,beam=[c['candidate_id'] for c in selected],
                   returned=[c['candidate_id'] for c in data['candidates']],
                   trial=trial,poses=poses.tolist(),endpoint_checks={i:batch[3*j:3*j+3]
                     for j,(i,*_) in enumerate(survivors)})

        data.update(planning_s=timings,inference_s=inference_s,samples=original_count,
                    inference_batches=0 if pool else 1,
                    retry_mode='fast' if pool else ('full' if args.get('_feedback_operation') else 'initial'),
                    previous_candidate_id=(args.get('_fast') or {}).get('previous_candidate_id'),
                    cache_rejection=args.get('_cached_rejection'),audit_ref=key('plan.json'),proposals_ref=key('proposals.npz'))
        (folder/'plan.json').write_text(json.dumps(dict(result=data,outcomes=status,source_indices=sample_ids,descriptor=self.hand.descriptor,
            excluded_from_previous_attempts=old,features=[v for _,_,v in measured],
            stages=audit,contact_evaluations=evaluated,depth_search=context.audit,contact_pairs=pairs,ranking=ranking.tolist(),public_camera_metadata=str(frame/'metadata.json'))))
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

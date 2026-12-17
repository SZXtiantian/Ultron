"""Evidence selection and a CPU perception capability under Kernel admission."""
import asyncio
import json
import math
from pathlib import Path
import re
import time
from agentic.kernel.identity import verifying_evidence

from agentic.sdk.errors import AgenticError
from agentic.sdk.contracts import identifier


def binding_for(history, target, before=None, binding_id=None, instance_id=None, *, world=None):
    def terms(s):
        return set(re.findall(r'[^\W_]+',s.casefold()))
    key=instance_id or (target if re.fullmatch('[0-9a-f]{32}',target) else None)
    available=[o for o in history if o['capability']=='perception.locate' and o['state']=='succeeded'
               and (not before or (o.get('result') or {}).get('observation_id')==before)
               and (not binding_id or o['id']==binding_id)]
    op=support_reference(available,key,target,binding_id,world=world)
    if not op and world and key and not binding_id:
        op=world.reference(key,history,before)
    if op:
        info=op['result']
        stable=world.canonical(info.get('object_id')) if world else info.get('object_id')
        if key and re.fullmatch('[0-9a-f]{32}',target) and (world.canonical(target) if world else target) not in (stable,info.get('instance_id')):
            return None
        if key and not re.fullmatch('[0-9a-f]{32}',target):
            aliases={label for o in history if o['capability']=='perception.locate'
                     and (o.get('result') or {}).get('status')=='PASS' and
                     (world.canonical(o['result'].get('object_id')) if world else o['result'].get('object_id'))==stable for label in locate_names(o['result'])}
            aliases.add(info['name'].casefold())
            if target.casefold() not in aliases:return None
        source=next((o for o in history if o['state']=='succeeded' and isinstance(o.get('result'),dict)
                     and o['result'].get('image_available') and o['result'].get('artifact_id')==info['observation_id']),None)
        if source:
            return op,dict(**{**info['region'],'name':info['name']},artifact_id=info['observation_id'],
                           source_operation_id=source['id'],instance_id=info['instance_id'],object_id=info.get('object_id'),
                           raw_object_id=info.get('object_id'),canonical_object_id=stable)
    if key:return None
    for op in reversed(history):
        if op['capability']!='evidence.bind_targets' or op['state']!='succeeded':
            continue
        if binding_id and op['id']!=binding_id:
            continue
        candidates=[b for b in op['result']['bindings'] if b['state']=='BOUND'
                    and (not before or b['artifact_id']==before)]
        exact=[b for b in candidates if b['name'].casefold()==target.casefold()]
        matches=exact or [b for b in candidates if terms(target) and terms(target)<=terms(b['name'])]
        if len(matches)==1:
            return op, matches[0]
    return None


def retention_binding(history, grip, target, before, binding_id, instance_id, *, world=None):
    prior=[o for o in history if o.get('finished_at') and o['finished_at']<=grip['started_at']]
    key=instance_id or (target if re.fullmatch('[0-9a-f]{32}',target) else None)
    attempt=measured_attempt(history,grip['id'])
    if world and world.episode and (attempt or grip['id'] in world.bindings):
        if not attempt:return None
        owner=grip['task_id']
        try:
            resource,info=world.grasp_source(owner,attempt)
        except (OSError,KeyError,TypeError,ValueError):
            return None
        stable=world.canonical(resource.producer_object)
        if key and world.resolve_id(key)!=stable:return None
        if re.fullmatch('[0-9a-f]{32}',target):
            if world.resolve_id(target)!=stable:return None
        elif target.casefold()!=resource.name.casefold():
            if not any(o['capability']=='perception.locate' and o['state']=='succeeded'
                       and o['result'].get('status')=='PASS' and target.casefold() in locate_names(o['result'])
                       and world.canonical(o['result'].get('object_id'))==stable for o in prior):return None
        owned={o['id']:o for o in prior if o['state']=='succeeded' and o.get('task_id')==owner}
        plan=owned.get(attempt['plan_operation'])
        contact=owned.get(attempt['motion_operation'])
        if not plan or not contact or plan['result'].get('status')!='PASS':return None
        if binding_id and binding_id!=resource.producer_operation:
            # A locate may have reused the exact stream measurement.
            supplied=owned.get(binding_id)
            if not supplied or supplied['capability']!='perception.locate' or any(
                    supplied['result'].get(k)!=info[k] for k in
                    ('status','object_id','instance_id','observation_id','point_cloud_ref','mask_ref')):
                return None
        if resource.source=='locate':
            producer=owned.get(resource.producer_operation)
            if (not producer or producer['capability']!='perception.locate'
                    or producer['finished_at']>plan['started_at']
                    or any(producer['result'].get(k)!=info[k] for k in
                           ('status','object_id','instance_id','observation_id','point_cloud_ref','mask_ref'))):
                return None
        else:
            # Stream measurements belong to the scene. Never fabricate a locate receipt.
            producer=dict(id=resource.producer_operation,capability='perception.stream',result=info)
        source=next((o for o in owned.values() if o['capability']=='robot.snapshot'
                     and o['result'].get('image_available') and o['result'].get('artifact_id')==resource.artifact
                     and o['finished_at']<=plan['started_at']),None)
        if not source:return None
        return producer,dict(info['region'],name=resource.name,artifact_id=resource.artifact,
            source_operation_id=source['id'],instance_id=resource.instance,object_id=resource.producer_object,
            raw_object_id=resource.producer_object,canonical_object_id=stable,resource_handle=resource.handle)
    current=support_reference(prior,key,None,world=world) if key else None
    stable=(current['result'].get('object_id') if current else None) or (attempt or {}).get('object_id')
    if key and not current:return None
    if world:stable=world.canonical(stable)
    if attempt and stable!=(world.canonical(attempt['object_id']) if world else attempt['object_id']):return None
    if not stable:return binding_for(prior,target,before,binding_id,instance_id,world=world)
    label=current['result']['name'] if current and target==key else target
    # Identity belongs to the measured attempt. A pre-grasp photograph may
    # have been taken after localization, without another segmentation.
    binding=binding_for(prior,label,(attempt or {}).get('before'),instance_id=stable,world=world)
    if not binding:
        binding=binding_for(prior,label,instance_id=stable,world=world)
    if not binding:return None
    if binding_id:
        supplied=next((o for o in history if o['id']==binding_id and o.get('state')=='succeeded'),None)
        if not supplied:return None
        evidence=supplied.get('result') or {}
        if supplied['capability']=='perception.locate':
            if (world.canonical(evidence.get('object_id')) if world else evidence.get('object_id'))!=stable:return None
        elif supplied['capability']=='evidence.bind_targets':
            info=binding[1]
            matches=[r for r in evidence.get('bindings',[]) if r.get('state')=='BOUND'
                     and r.get('artifact_id')==info['artifact_id'] and r.get('pixel')==info.get('pixel')]
            if len(matches)!=1:return None
        else:return None
    return binding


def grip_context(history, binding, grip, measured, photo, target=None):
    """Only public measurements from this closure, joined to its pre-contact identity."""
    bind,instance=binding or (None,dict(name=target,object_id=None,instance_id=None))
    obj=instance.get('canonical_object_id',instance['object_id'])
    contact=next((op for op in reversed(history) if op['capability']==measured['capability']
                  and op['state']=='succeeded' and op.get('finished_at')
                  and op['finished_at']<=grip['started_at']),None)
    if not contact or not contact['result'].get('target_reached') or not grip['result'].get('command_completed'):
        return None
    # Stability is measured evidence, not a prerequisite for assessing a completed closure.
    motions=[op for op in history if op['capability']==measured['capability']
             and op['state']=='succeeded' and op.get('finished_at')
             and grip['finished_at']<=op['started_at'] and op['finished_at']<=photo['started_at']]
    if not motions or motions[-1]['id']!=measured['id']:
        return None
    def receipt(op):
        fields=('frame_id','position_m','orientation_xyzw','target_position_m','target_reached',
                'command_completed','target_opening','opening','stable','translation_error_m')
        return dict(operation_id=op['id'],**{k:op['result'][k] for k in fields if k in op['result']})
    earlier=[]
    for op in history:
        if op['capability']!='evidence.verify' or op['state']!='succeeded' or not op.get('finished_at'):
            continue
        value=op.get('result') or {}
        if value.get('service_error'):continue
        if (grip['finished_at']<=op['started_at'] and op['finished_at']<=photo['started_at']
                and value.get('effect')=='payload_held' and value.get('object_id')==obj
                and (obj or value.get('target')==target)
                and value.get('active_references',{}).get('grip_operation_id')==grip['id']):
            earlier.append(dict(operation_id=op['id'],**{k:value.get(k) for k in
                ('status','method','reason','source_operation_id')}))
    return dict(object_id=obj,instance_id=instance['instance_id'],source_center_m=bind['result'].get('center_m') if bind else None,
                source_region={k:instance.get(k) for k in ('name','pixel','bounds','artifact_id')},
                contact=receipt(contact),closure=receipt(grip),inspection=receipt(motions[0]),
                current_pose=receipt(measured),earlier_verifications=earlier)


def retention_verdict(observation):
    """A missing mask, an occluded jaw or an unsupported binary answer proves neither outcome."""
    if (observation.get('identified') is not True or
            observation.get('visibility') not in ('clear','partial') or
            observation.get('conflict') is not False or not observation.get('observation')):
        return 'UNKNOWN'
    if observation.get('verdict')=='yes' and observation.get('basis')=='lifted_with_gripper':
        return 'PASS'
    if (observation.get('verdict')=='no' and observation.get('visibility')=='clear'
            and observation.get('basis') in ('visible_target_separated','observed_drop')):
        return 'FAIL'
    return 'UNKNOWN'


def sensor_verdict(feedback, fields, target):
    """Fields have meaning only when the installed device declares their semantics."""
    if fields.get('slip') and feedback.get(fields['slip']) is True:
        return 'FAIL','measured_slip'
    if fields.get('contact') and feedback.get(fields['contact']) is False:
        return 'FAIL','measured_no_contact'
    identity=feedback.get(fields.get('object_id'))
    if fields.get('contact') and feedback.get(fields['contact']) is True and identity is not None:
        if identity==target:
            return 'PASS','contact_and_identified_payload'
        return 'FAIL','different_identified_payload'
    return 'UNKNOWN','opening_and_command_receipt_do_not_identify_payload'


def semantic_category(name):
    """Planner instance suffixes are local names, not segmentation prompts."""
    return re.sub(r'(?<=.)_(?:[a-z]|[0-9]+)$','',name.strip().casefold())


def locate_names(info):
    return {s.casefold() for s in (info.get('name'),info.get('planner_alias')) if s}


def support_reference(history, key, name, binding_id=None, *, world=None):
    """Resolve an owned detection. A name can identify an anchor only if unique."""
    matches={}
    for op in reversed(history):
        info=op.get('result') or {}
        if op['capability']!='perception.locate' or op['state']!='succeeded' or info.get('status')!='PASS':continue
        if not info.get('instance_id') or not info.get('name'):
            continue
        stable=info.get('object_id') or info.get('instance_id')
        if world:
            stable=world.canonical(stable)
        if key:
            if (world.canonical(key) if world else key) in (stable,info.get('instance_id')) and (not binding_id or op['id']==binding_id):return op
        elif binding_id and op['id']==binding_id:return op
        elif not binding_id and name and name.casefold() in locate_names(info):
            matches.setdefault(stable,op)
    if key and world and not binding_id:
        return world.reference(key,history)
    return next(iter(matches.values())) if len(matches)==1 else None


def transport_receipts(history, binding, cutoff, foreign_command_at=None):
    """Select measured endpoints of one owned, positively identified carry before acquisition."""
    source = binding['result']
    observed = source.get('acquired_at')
    if observed is None or (foreign_command_at is not None and foreign_command_at >= observed):
        return None
    past = [o for o in history if o.get('started_at') is not None and observed <= o['started_at'] <= cutoff]
    commands = [o for o in past if o['kind']=='command']
    if any(o['state']!='succeeded' or not o.get('finished_at') or o['finished_at']>cutoff for o in commands):
        return None
    grips = [o for o in commands if o['capability']=='robot.set_gripper']
    if len(grips)<2:
        return None
    close, release = grips[-2:]
    closed, opened = close['result'], release['result']
    if not (closed.get('command_completed') and closed.get('target_opening')==0
            and opened.get('target_reached') and opened.get('target_opening')==1):
        return None
    verified = [o for o in past if o['capability']=='evidence.verify' and o['state']=='succeeded'
                and close['finished_at'] <= o['started_at'] and o['finished_at'] <= release['started_at']
                and (o.get('result') or {}).get('effect')=='payload_held']
    if not verified:
        return None
    held = verified[-1]
    evidence = held['result']
    refs = evidence.get('source_operation_ids', [])
    attempt = evidence.get('grasp_attempt') or {}
    if evidence.get('status')!='PASS' or close['id'] not in refs:
        return None
    if binding['id'] not in refs and not (source.get('object_id') and attempt.get('object_id')==source['object_id']):
        return None
    moves = [o for o in commands if o['capability']=='robot.move_tip']
    contact = [o for o in moves if o['finished_at'] <= close['started_at']]
    end = [o for o in moves if close['finished_at'] <= o['started_at'] and o['finished_at'] <= release['started_at']]
    if not contact or not end or any(o['capability'] not in ('robot.set_gripper','robot.move_tip') for o in commands):
        return None
    if any(not o['result'].get('target_reached') for o in moves if o['started_at']>=contact[-1]['started_at']):
        return None
    def pose(op):
        r=op['result']
        return {k:r.get(k) for k in ('frame_id','position_m','orientation_xyzw')}
    return dict(contact=pose(contact[-1]),release=pose(end[-1]),source_instance_id=source['instance_id'],
                source_operation_ids=[binding['id'],contact[-1]['id'],close['id'],held['id'],end[-1]['id'],release['id']])


def _matching_contacts(candidates, move):
    # Close alternatives may share the arrival ball. The issued target disambiguates
    # their identity, but never substitutes for a measured pose or a reached receipt.
    import math
    pose=move.get('result') or {}
    if not pose.get('target_reached') or not pose.get('position_m'):
        return []
    quat=pose.get('orientation_xyzw') or (move.get('params') or {}).get('orientation_xyzw')
    matches=[c for c in candidates if math.dist(c['position_m'],pose['position_m'])<.005
             and (c.get('orientation_xyzw') is None or (quat and
                  abs(sum(a*b for a,b in zip(c['orientation_xyzw'],quat)))>math.cos(.10/2)))]
    if len(matches)>1:
        issued=pose.get('target_position_m') or (move.get('params') or {}).get('position_m')
        if issued:
            matches=[c for c in matches if math.dist(c['position_m'],issued)<1e-6]
    return matches


def measured_attempt(history,grip_id):
    """Join the journal's measured contact to a unique offered model candidate."""
    import math
    grip=next((o for o in history if o['id']==grip_id and o['capability']=='robot.set_gripper'),None)
    if not grip or (grip.get('result') or {}).get('target_opening')!=0.:return None
    contact=measured_contact(history,grip['started_at'])
    if not contact:return
    op,move,c=contact
    plan=op['result']
    return dict(candidate=c['candidate_id'],plan_operation=op['id'],close_operation=grip_id,
                motion_operation=move['id'],observed_contact=move['result'],gripper_receipt=grip['result'],
                before=plan['observation_id'],object_id=plan['object_id'],instance_id=plan.get('instance_id'),
                point_cloud_ref=plan['point_cloud_ref'],proposals_ref=plan['proposals_ref'],
                features=c['features'],sample_index=c['sample_index'])


def measured_contact(history,before):
    moves=[o for o in history if o['capability']=='robot.move_tip' and o.get('finished_at')
           and not (o.get('result') or {}).get('reused') and o['finished_at']<=before]
    if not moves:return None
    move=max(moves,key=lambda r:r['finished_at'])
    pose=move.get('result') or {}
    if not pose.get('target_reached') or not pose.get('orientation_xyzw'):return None
    for op in reversed(history):
        if op['capability']!='grasp.plan' or not op.get('finished_at') or op['finished_at']>move['started_at']:continue
        plan=op.get('result') or {}
        matches=_matching_contacts([c for c in plan.get('candidates',[]) if c.get('candidate_id') and c.get('orientation_xyzw')],move)
        if len(matches)>1:return None
        if len(matches)==1:
            return op,move,matches[0]
    return None


# Parent ACB owns these counters across policy/lease revisions. Timestamps include
# observation, planning, command completion and scheduler waits.
RECOVERY_LIMITS=dict(grasps=3,stalls=2,object_calls=4,episode_calls=6,call_seconds=60,
                     seconds=180,retreats=2,distances_m=[.02,.04,.06],visibility=.80)


def recovery_book(row,episode):
    book=row.get('grasp_recovery')
    if not book or book['episode']!=episode:
        book=row['grasp_recovery']=dict(episode=episode,attempts={},failures={},calls=0,
            by_target={},elapsed=0.,active=None,blocked={},completed={},seen=[],stalls=0)
    return book


def recovery_remaining(book):
    active=book['active']
    used=book['elapsed']+(max(0.,time.time()-active['since']) if active else 0.)
    return RECOVERY_LIMITS['seconds']-used


def recovery_limit(book,target):
    if recovery_remaining(book)<=0:return 'recovery_time_exhausted'
    if book['calls']>=RECOVERY_LIMITS['episode_calls']:return 'episode_recovery_models_exhausted'
    if book['by_target'].get(target,0)>=RECOVERY_LIMITS['object_calls']:return 'target_recovery_models_exhausted'
    if len(book['attempts'].get(target,[]))>=RECOVERY_LIMITS['grasps']:return 'grasp_attempts_exhausted'
    if book['stalls']>=RECOVERY_LIMITS['stalls']:return 'recovery_no_progress'


def reserve_recovery_model(store,db,row,episode,request,purpose):
    book=row.get('grasp_recovery')
    if not book or book['episode']!=episode:return
    active=book['active']
    if not active and row.get('runtime_kind')=='harness':
        route=row.get('transport_request') or {}
        if (route.get('episode')==episode and route.get('epoch')==row['agent_epoch']
                and 'finished' not in route):
            active=route
    if not active:return
    target=active['target']
    if active['stage'] in ('reset','resetting'):
        raise AgenticError('precondition_failed','Resolve the confirmed failure without additional inference')
    timing=dict(book,active=active)
    limit=recovery_limit(timing,target)
    # A third close may still need its own verification, but never a fourth strategy.
    if limit and not (limit=='grasp_attempts_exhausted' and active.get('retry_grip')
                      and purpose in ('verification_shadow','verification')):
        raise AgenticError(limit,'Recovery allowance exhausted')
    book['calls']+=1
    book['by_target'][target]=book['by_target'].get(target,0)+1
    timeout=min(RECOVERY_LIMITS['call_seconds'],recovery_remaining(timing),row['deadline']-time.time())
    if timeout<=0:raise AgenticError('recovery_time_exhausted','Recovery deadline')
    store.event(db,row['acb_id'],'recovery.model_reserved',dict(request=request,purpose=purpose,
        target=target,grip=active['grip'],total=book['calls'],timeout=timeout))
    return timeout


def same_contact(a,b):
    """Use the existing failed-contact ball and symmetry-aware tool axes."""
    if math.dist(a['position_m'],b['position_m'])>=.008:return False
    if not a.get('model_pose') or not b.get('model_pose'):return True
    for axis in (0,2):
        dot=sum(a['model_pose'][i][axis]*b['model_pose'][i][axis] for i in range(3))
        if (abs(dot) if axis==0 else dot)<math.cos(.25):return False
    return True


def reserve_grasp(book,target,grip,candidate,plan):
    attempts=book['attempts'].setdefault(target,[])
    if grip in attempts:raise AgenticError('duplicate_grip','Closure already reserved')
    if len(attempts)>=RECOVERY_LIMITS['grasps']:
        raise AgenticError('grasp_attempts_exhausted','No fourth grasp')
    if target in book['blocked']:raise AgenticError(book['blocked'][target],'Recovery ended')
    if target in book['completed']:raise AgenticError('completed_subgoal','Placement already verified')
    active=book['active']
    if active:
        reason=recovery_limit(book,target)
        if reason:raise AgenticError(reason,'Recovery limit')
        if target!=active['target'] or active.get('plan')!=plan or active.get('retry_grip'):
            raise AgenticError('recovery_scope','Expected checked replacement plan')
    for failure in book['failures'].values():
        if failure.get('retry_target',failure['target'])==target and same_contact(failure['contact'],candidate):
            raise AgenticError('previously_failed_contact','Change the actual grasp')
    attempts.append(grip)
    if active:active['retry_grip']=grip


def register_failure(world,owner,grip,*,event=None,verify=None):
    """Accept only the live, committed LOST relation and its actual measured grip."""
    rel=world.retention(owner,grip)
    if (not rel or rel['monitor_status']!='LOST' or rel['status']!='FAIL'
            or world.kernel.effects.grip_operation(owner,'ladder')!=grip
            or world._grip_fence.get(owner)!=grip or world._ended):return
    binding=world.bindings.get(grip)
    if not binding or binding['owner_acb']!=owner:return
    if event and (not event.get('kernel_accepted') or event['episode_id']!=world.episode
            or event['grip_operation_id']!=grip or event['owner_acb_id']!=owner
            or list(event['evidence_refs'])!=rel['evidence_refs']):return
    if verify and (verify.task_id!=owner or verify.id not in rel['evidence_refs']
                   or verify.result.get('service_error') or verify.result.get('status')!='FAIL'):return
    if not (event or verify):return
    history=world.kernel.acbs.agent.history(owner)
    attempt=measured_attempt(history,grip)
    if not attempt or (attempt['plan_operation'],attempt['candidate'])!=(
            binding['plan_operation'],binding['candidate']):return
    plan=next(o['result'] for o in history if o['id']==attempt['plan_operation'])
    candidate=next(p for p in plan['candidates'] if p['candidate_id']==attempt['candidate'])
    _,source=world.resource(binding['handle'],owner)
    target=world.canonical(attempt['object_id'])
    if target!=world.canonical(rel['subject']):return
    route=next((p for p in [plan.get('operation_plan'),*plan.get('alternatives',[])]
                if p and p['candidate_id']==attempt['candidate']),{})
    destination=world.resolve_id(route.get('destination_id')) if route.get('destination_id') else None
    with world.store.edit(owner) as (db,row):
        book=recovery_book(row,world.episode)
        if grip in book['failures']:return
        now=time.time()
        ref=verify.id if verify else event['event_id']
        attempts=book['attempts'].setdefault(target,[])
        if grip not in attempts:attempts.append(grip)
        failure=dict(ref=ref,owner=owner,episode=world.episode,grip=grip,target=target,
            source='evidence.verify' if verify else event['source'],accepted_at=now,
            reason=rel['reason'],observed_step=rel['observed_step'],evidence_refs=rel['evidence_refs'],
            plan=attempt['plan_operation'],candidate=attempt['candidate'],destination=destination,
            observed_center_m=source.get('center_m'),axis_yaw_rad=source.get('yaw_rad'),source_ref=binding['handle'],
            contact={k:candidate.get(k) for k in ('position_m','orientation_xyzw','model_pose','approach_direction')},
            release_blocked=bool(verify and verify.result.get('release_blocked')) or rel['reason']=='wrong_object_grasped')
        book['failures'][grip]=failure
        old=book['active']
        if old:
            book['failures'][old['grip']]['outcome']='retry_failed'
            world.store.event(db,owner,'recovery.retry_failed',dict(previous=old['ref'],grip=grip,ref=ref))
        book.update(active=dict(grip=grip,target=target,ref=ref,since=old['since'] if old else now,
                                visited=[],stage='reset'),stalls=0)
        world.store.event(db,owner,'grasp.failure_accepted',failure)
        return ref


def accepted_feedback(row,episode):
    book=row.get('grasp_recovery',{})
    if book.get('episode')!=episode:return []
    # Keep the recorded failure immutable. Project only its retry scope onto a rebound goal.
    return [dict(v,target=v.get('retry_target',v['target'])) for v in book['failures'].values()
            if v['owner']==row['acb_id'] and v['episode']==episode]


def unsuccessful_grasps(history,accepted=()):
    """Match a confirmed empty grasp to a measured descent and a previously offered candidate."""
    by_id={op['id']:op for op in history}
    rejected=[]
    recorded=set()
    for failure in accepted:
        grip=failure['grip']
        if grip in recorded or by_id.get(grip,{}).get('task_id')!=failure['owner']:continue
        actual=measured_attempt(history,grip)
        if not actual or (actual['candidate'],actual['plan_operation'])!=(failure['candidate'],failure['plan']):continue
        plan=by_id[failure['plan']]['result']
        c=next(c for c in plan['candidates'] if c['candidate_id']==failure['candidate'])
        recorded.add(grip)
        rejected.append(dict(object_id=failure['target'],model_pose=c.get('model_pose'),features=c.get('features'),
            position_m=c['position_m'],width_m=c.get('width_m'),axis_fraction=c.get('axis_fraction'),
            candidate_id=c['candidate_id'],point_cloud_ref=plan.get('point_cloud_ref'),grip_operation_id=grip,
            observed_center_m=failure['observed_center_m'],axis_yaw_rad=failure['axis_yaw_rad'],
            operation_id=failure['ref'],reason='confirmed_empty_or_lost'))
    for verify in history:
        value=verify.get('result') or {}
        if verify['capability']=='robot.move_tip' and value.get('command_completed') and value.get('target_reached') is False:
            # A received terminal pose is safe to use as feedback. A lost
            # command acknowledgement has no such interpretation.
            target=value.get('target_position_m')
            if not target:continue
            for plan in reversed(history):
                if plan['capability']!='grasp.plan' or not plan.get('finished_at') or plan['finished_at']>verify['started_at']:continue
                p=plan.get('result') or {}
                candidates=[c for c in p.get('candidates',[]) if c.get('model_pose') and
                            any(sum((a-b)**2 for a,b in zip(target,c[k]))<1.e-10 for k in ('position_m','approach_m'))]
                if len(candidates)==1:
                    c=candidates[0]
                    rejected.append(dict(object_id=p.get('object_id'),model_pose=c['model_pose'],features=c.get('features'),
                        candidate_id=c['candidate_id'],position_m=c['position_m'],axis_fraction=c['axis_fraction'],
                        axis_yaw_rad=None,width_m=c['width_m'],reason='measured_motion_miss',operation_id=verify['id']))
                    break
            continue
        if verify['capability']!='evidence.verify' or value.get('effect')!='payload_held' or value.get('status')!='FAIL':continue
        grips=[by_id[k] for k in value.get('source_operation_ids',[]) if k in by_id and by_id[k]['capability']=='robot.set_gripper']
        if not grips:continue
        active=(value.get('active_references') or {}).get('grip_operation_id')
        grip=next((g for g in grips if g['id']==active),None) if active else grips[-1]
        if not grip or grip['id'] in recorded:continue
        recorded.add(grip['id'])
        moves=[o for o in history if o['capability']=='robot.move_tip' and o['state']=='succeeded' and o['finished_at']<=grip['started_at']]
        if not moves:continue
        pose=moves[-1]['result']
        if not pose.get('target_reached'):continue
        # Legacy logs only stamped completion. Preserve their journal order too.
        contact=moves[-1]
        cutoff=contact.get('started_at') or contact['finished_at']
        for op in reversed(history[:history.index(contact)]):
            p=op.get('result') or {}
            if op['capability']!='grasp.plan' or op['state']!='succeeded' or op['finished_at']>cutoff:continue
            matched=_matching_contacts(p.get('candidates',[]),moves[-1])
            if not matched:continue
            if len(matched)!=1:break
            c=matched[0]
            observed=next((x['result'] for x in reversed(history) if x['capability']=='perception.locate'
                           and x['state']=='succeeded' and x['result'].get('instance_id')==p.get('instance_id')), {})
            rejected.append(dict(object_id=p.get('object_id'),axis_fraction=c['axis_fraction'],yaw_rad=c.get('yaw_rad'),
                                 model_pose=c.get('model_pose'),candidate_id=c.get('candidate_id'),features=c.get('features'),
                                 point_cloud_ref=p.get('point_cloud_ref'),observed_center_m=observed.get('center_m'),observed_extent_m=observed.get('extent_m'),axis_yaw_rad=observed.get('yaw_rad'),width_m=c.get('width_m'),
                                 position_m=c['position_m'],reason='confirmed_empty_or_lost',operation_id=verify['id']))
            break
    return rejected


def recovery_feedback(history, event_id, instance_id, frame_time, foreign_command_at=None, observation_id=None,
                      *,accepted=(),target=None):
    """Resolve physical feedback exclusively from this ACB's completed operation journal."""
    failure=next((f for f in accepted if f['ref']==event_id),None)
    if failure:
        since=failure['accepted_at']
        if since>frame_time or (foreign_command_at is not None and foreign_command_at>=since):
            return dict(status='UNKNOWN',reason='feedback_requires_fresh_owned_observation')
        reset=[o for o in history if o.get('kind')=='command' and since<(o.get('started_at') or 0)<=frame_time]
        if not reset or any(o.get('task_id')!=failure['owner'] or o['state']!='succeeded'
                or not o.get('finished_at') or o['finished_at']>frame_time
                or not (o.get('result') or {}).get('command_completed')
                or not o['result'].get('target_reached') or o.get('owner',{}).get('reset_ref')!=event_id
                for o in reset) or reset[-1]['result'].get('target_opening')!=1:
            return dict(status='UNKNOWN',reason='unconfirmed_recovery_reset')
        matched=[r for r in unsuccessful_grasps(history,accepted)
                 if r['object_id']==target and r['reason']=='confirmed_empty_or_lost']
        if failure['target']!=target or not any(r['operation_id']==event_id for r in matched):
            return dict(status='UNKNOWN',reason='remeasure_and_bind_failed_target')
        return dict(status='PASS',reason='confirmed_failed_contact',rejected=matched,
                    failure_class=failure['reason'],feedback_operation=event_id,prior_trajectory_valid=False,
                    gripper_state='observed_open')
    event=next((op for op in history if op['id']==event_id),None)
    if not event or not event.get('finished_at') or event['finished_at']>frame_time:
        return dict(status='UNKNOWN',reason='feedback_requires_fresh_owned_observation')
    value=event.get('result') or {}
    if foreign_command_at is not None and foreign_command_at>=event['started_at']:
        return dict(status='UNKNOWN',reason='intervening_foreign_operation')
    # An acknowledged reopen after confirmed failure does not erase the failed contact.
    # A new frame must still establish the current target identity below.
    subsequent=[op for op in history if op.get('kind')=='command' and
                event['finished_at']<(op.get('started_at') or 0)<=frame_time]
    opened=False;last_measured=None
    for op in sorted(subsequent,key=lambda o:o['started_at']):
        receipt=op.get('result') or {}
        completed=op.get('state')=='succeeded' and 0<(op.get('finished_at') or 0)<=frame_time
        if value.get('effect')=='payload_held' and value.get('status')=='FAIL' and completed:
            if op['capability']=='robot.set_gripper' and receipt.get('target_reached') and receipt.get('target_opening')==1.:
                opened=True
                continue
            if opened and op['capability']=='robot.move_tip' and receipt.get('command_completed'):
                xyz=receipt.get('position_m');quat=receipt.get('orientation_xyzw')
                if receipt.get('target_reached'):
                    last_measured=None
                    continue
                if xyz and len(xyz)==3 and quat and len(quat)==4 and all(math.isfinite(v) for v in [*xyz,*quat]):
                    last_measured={'position_m':xyz,'orientation_xyzw':quat,'operation':op['id']}
                    continue
        return dict(status='UNKNOWN',reason='physical_state_changed_after_feedback',historical_operation=event_id)
    detail=dict(feedback_operation=event_id)
    if event['capability']=='robot.move_tip':
        reason='correct_remaining_pose_after_checking_retention' if value.get('command_completed') and value.get('target_reached') is False else 'reconcile_motion_state'
        return dict(status='UNKNOWN',reason=reason,measured_pose=value.get('position_m'),**detail)
    if event['capability']!='evidence.verify' or value.get('effect')!='payload_held':
        return dict(status='UNKNOWN',reason='expected_payload_feedback',**detail)
    if value.get('status')!='FAIL':
        reason='keep_holding_and_correct_remaining_path' if value.get('status')=='PASS' else 'supplement_evidence_in_place'
        return dict(status='UNKNOWN',reason=reason,**detail)
    identities={(op.get('result') or {}).get('object_id') for op in history if op['capability']=='perception.locate'
                and (observation_id is None or (op.get('result') or {}).get('observation_id')==observation_id)
                and instance_id in ((op.get('result') or {}).get('instance_id'),(op.get('result') or {}).get('object_id')) and (op.get('result') or {}).get('status')=='PASS'}
    matched=[r for r in unsuccessful_grasps(history) if r['operation_id']==event_id and r.get('object_id') in identities and r.get('object_id')]
    if not matched:
        return dict(status='UNKNOWN',reason='remeasure_and_bind_failed_target',**detail)
    return dict(status='PASS',reason='confirmed_failed_contact',rejected=matched,failure_class=value.get('reason'),prior_trajectory_valid=False,measured_recovery_pose=last_measured,gripper_state='observed_open' if subsequent else 'needs_observation',**detail)


def offline_environment():
    import os
    allowed=('PATH','HOME','LANG','TMPDIR','LD_LIBRARY_PATH','CUDA_VISIBLE_DEVICES','CUDA_HOME',
             'OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','TORCH_HOME','HF_HOME')
    return {k:os.environ[k] for k in allowed if k in os.environ}


class PerceptionWorker:
    """A private adapter process. Admission and operation ownership stay in the Kernel."""
    def __init__(self,python,model_root,runtime,adapter='sam3',*,streaming=False):
        self.python=python
        self.root=model_root
        self.runtime=runtime
        self.lock=asyncio.Lock()
        self.process=None
        self.adapter=adapter
        self.streaming=streaming

    async def close(self):
        process,self.process=self.process,None
        if process is not None and process.returncode is None:
            try:process.kill()
            except ProcessLookupError:pass
            await process.wait()

    async def request(self,store,params):
        async with self.lock:
            if self.process is None or self.process.returncode is not None:
                if self.streaming and (params.get('session_id') or params['step']!=0):
                    return dict(status='UNKNOWN',reason='tracking_continuity_lost')
                script=Path(__file__).resolve().parents[2]/'adapters'/(self.adapter+'_ladder.py')
                log=self.runtime/'var/log'/(self.adapter+('-stream' if self.streaming else '')+'-worker.log')
                log.parent.mkdir(parents=True,exist_ok=True)
                with log.open('ab') as stream:
                    self.process=await asyncio.create_subprocess_exec(
                        self.python,'-u',str(script.with_name('offline_worker.py')),script.name,str(store),str(self.root),
                        env=offline_environment(),
                        stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=stream,limit=2**20)
            try:
                self.process.stdin.write(json.dumps(params).encode()+b'\n')
                await self.process.stdin.drain()
                line=await asyncio.wait_for(self.process.stdout.readline(),None if verifying_evidence() else 90)
                if not line:raise ValueError('segmenter_exited')
                return json.loads(line)
            except asyncio.CancelledError:
                await self.close()
                raise
            except (OSError,ValueError,asyncio.TimeoutError):
                await self.close()
                reason='tracking_continuity_lost' if self.streaming else self.adapter+'_worker_unavailable'
                return dict(status='UNKNOWN',reason=reason,method=self.adapter)


def finger_evidence(close, now, previous):
    values = (close.get('opening'), now, previous, close.get('target_opening'))
    if (any(type(v) not in (float, int) or not math.isfinite(v) or not 0 <= v <= 1 for v in values)
            or not isinstance(close.get('stable'), bool)
            or not isinstance(close.get('command_completed'), bool)):
        return None
    return (close['command_completed'] and close['stable'] and close['target_opening'] == 0
            and close['opening'] > .05 and now > .05 and abs(now-previous) < .01
            and now > close['opening'] - .08)


def inspection_measurements(world, owner, history, attempt, photo):
    before, after, previous = world.inspection_frames(owner, history, attempt, photo)
    close, contact = attempt['closure'], attempt['contact']['position_m']
    now, prev = after.get('gripper_opening'), previous.get('gripper_opening')
    lift = attempt['inspection']['position_m'][2] - contact[2]
    if not math.isfinite(lift) or lift <= 0:
        raise ValueError('no_measured_lift')
    return dict(before_artifact_id=before['artifact_id'], after_artifact_id=after['artifact_id'],
                before_step=before['step'], after_step=after['step'], grasp_xyz_m=contact,
                actual_lift_m=lift, target_reached=attempt['inspection']['target_reached'],
                opening_after_close=close.get('opening'), opening_after_lift=now, opening_previous_step=prev,
                fingers_stopped_on_something=finger_evidence(close, now, prev))


async def compare(kernel, python, params):
    from agentic.kernel.identity import identity
    parent=kernel.scheduler.operations[identity.get()['operation_id']]
    frames=[params[k] for k in ('before','after','object_frame') if k in params]
    inspection=(params.get('target') or {}).get('_inspection')
    if inspection is not None:
        if not verifying_evidence() or not isinstance(inspection,dict) or params.get('operation'):
            raise AgenticError('unauthorized','Only evidence.verify can bind inspection feedback')
        frames.append(inspection['source'])
    store=(kernel.config.root/'var/data/photos').resolve()
    with kernel.acbs.store.connection() as db:
        for frame in frames:
            if not identifier(frame) or not db.execute(
                    'SELECT 1 FROM native_artifacts WHERE acb=? AND id=?',(parent.task_id,frame)).fetchone():
                raise AgenticError('evidence','Expected an image owned by the calling ACB')
            directory=store/frame
            if directory.resolve()!=directory or any((directory/f).is_symlink() for f in ('frame.jpg','rgbd.npz')):
                raise AgenticError('evidence','Invalid camera artifact path')
    if params.get('operation')=='grasp.plan':
        backend=params.get('backend') or kernel.config.vision.get('grasp_backend','geometry')
        if backend=='graspgenx':
            if 'section' in params or params.get('exclude_sections'):
                return dict(status='UNKNOWN',reason='section_indices_require_geometry_backend',candidates=[])
            if kernel.discovery.graspgenx is None:
                return dict(status='UNKNOWN',reason='graspgenx_not_configured',candidates=[])
            params['_adaptation']=kernel.config.vision.get('grasp_adaptation','zero')
            params['_seed']=kernel.config.vision.get('grasp_seed')
            return await kernel.discovery.graspgenx.request(store,params)
    if inspection is None and params.get('operation') in (None,'perception.locate','geometry.spatial_relation'):
        backend=params.get('backend') or kernel.config.vision.get('instance_segmenter','grabcut')
        if backend=='sam3':
            worker=getattr(kernel.discovery,'sam3',None)
            if worker is None:return dict(status='UNKNOWN',reason='sam3_not_configured')
            return await worker.request(store,params)
    return await cpu_geometry(python,store,params)


async def cpu_geometry(python,store,params):
    worker=Path(__file__).resolve().parents[2]/'adapters/rgbd_evidence.py'
    child=await asyncio.create_subprocess_exec(python,str(worker.with_name('offline_worker.py')),worker.name,str(store),env=offline_environment(),
                stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
    try:
        out,err=await asyncio.wait_for(child.communicate(json.dumps(params).encode()),None if verifying_evidence() else 20)
        if child.returncode:
            raise AgenticError('perception_unavailable','Registered RGB-D worker did not return a result')
        return json.loads(out)
    finally:
        if child.returncode is None:
            child.kill()
            await child.wait()



def local_retry_context(history, event_id, params, scope, frame_time, foreign_command_at=None):
    """A seed reference is only valid inside the first inspection's live transfer scope."""
    if not scope or not params.get('destination_id') or params.get('recovery_from')!=event_id:return
    owned=[op for op in history if op.get('scope_id')==scope and op.get('app_call')]
    if len({op['app_call'] for op in owned})!=1:return
    if any(o.get('kind')=='command' and (o.get('uncertain_resources') or
           not o.get('finished_at') or o['finished_at']>frame_time) for o in history):return
    ledger={op['id']:op for op in owned if op.get('state')=='succeeded' and op.get('finished_at')}
    event=ledger.get(event_id)
    if not event or event['capability']!='evidence.verify':return
    report=event.get('result') or {}
    if report.get('effect')!='payload_held' or report.get('status')!='FAIL':return
    plans=[o for o in owned if o['capability']=='grasp.plan' and o.get('started_at',0) and o['started_at']<frame_time]
    if len(plans)!=1 or plans[0]['id'] not in ledger:return
    op=plans[0]
    if foreign_command_at is not None and foreign_command_at>=op['started_at']:return
    if any(o.get('kind')=='command' and o.get('scope_id')!=scope and
           o['finished_at']>=op['started_at'] for o in history):return
    plan=op['result']
    if not plan.get('audit_ref') or plan.get('recovery_operation'):return
    commands=sorted([o for o in owned if o.get('kind')=='command'],key=lambda x:x.get('started_at') or 0)
    if any(o['id'] not in ledger or o['finished_at']>frame_time or o.get('uncertain_resources')
           or not (o.get('result') or {}).get('command_completed') for o in commands):return
    grips=[o for o in commands if o['capability']=='robot.set_gripper']
    if len(grips)!=2:return
    closed,opened=grips
    if (closed['id'] not in report.get('source_operation_ids',[]) or not closed['result'].get('stable')
            or not opened['result'].get('target_reached') or opened['result'].get('target_opening')!=1.
            or opened['started_at']<event['finished_at'] or commands[-1]!=opened):return
    matched=measured_attempt(owned,closed['id'])
    if not matched or matched['plan_operation']!=op['id']:return
    post=commands[commands.index(closed)+1:-1]
    if len(post)!=1 or post[0]['capability']!='robot.move_tip' or post[0]['finished_at']>event['started_at']:return
    path=plan['operation_plan']
    inspection=post[0]['result']
    if (path['candidate_id']!=matched['candidate'] or not inspection.get('target_reached')
            or not inspection.get('target_position_m')
            or math.dist(inspection['target_position_m'],path['inspection']['position_m'])>1e-6):return
    candidate=next((c for c in plan['candidates'] if c['candidate_id']==matched['candidate']),None)
    if not candidate or not candidate.get('family_id'):return
    readings=[o['result'] for o in ledger.values() if o['capability']=='perception.locate'
              and (o.get('result') or {}).get('status')=='PASS']
    for key in ('instance_id','destination_id'):
        prior=next((r for r in readings if r.get('instance_id')==op['params'][key]
                    and r.get('observation_id')==plan['observation_id']),None)
        now=next((r for r in readings if r.get('instance_id')==params[key]
                  and r.get('observation_id')==params['before']),None)
        if not prior or not now or not now.get('object_id') or now['object_id']!=prior.get('object_id'):return
        if not any(r.get('reference')==prior['instance_id'] and r.get('confirmed_id')==now['object_id']
                   and r.get('current_frame')==params['before'] and r.get('reason')=='surface_stationary'
                   for r in readings):return
        if not stationary_centers(prior,now):return
    return dict(audit=plan['audit_ref'],plan_operation=op['id'],before=plan['observation_id'],
                failed_operation_id=event_id,previous_candidate_id=matched['candidate'],
                family_id=candidate['family_id'],variant_id=candidate['variant_id'])


def stationary_centers(old,new):
    tol=min(.003,min(old['extent_m'][:2])/6.)
    return math.dist(new['center_m'],old['center_m'])<=tol

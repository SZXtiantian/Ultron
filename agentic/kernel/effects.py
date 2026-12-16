"""Physical preconditions declared by device bindings, enforced under admission."""
import asyncio
import time
import json
import math
from agentic.sdk.errors import AgenticError


class EffectState:
    def __init__(self,store,device_instance,world=None):
        self.world=world
        self.device_instance=device_instance
        self.store=store
        with store.transaction() as db:
            db.execute('CREATE TABLE IF NOT EXISTS device_effects(device TEXT PRIMARY KEY,body TEXT NOT NULL)')

    def state(self,db,device):
        record=db.execute('SELECT body FROM device_effects WHERE device=?',(device,)).fetchone()
        return json.loads(record[0]) if record else {}

    def save(self,db,device,state):
        db.execute('INSERT OR REPLACE INTO device_effects VALUES(?,?)',(device,json.dumps(state)))

    def grip_operation(self, task_id, device):
        with self.store.connection() as db:
            state = self.state(db, self.device_instance(device))
            return state.get('grip_operation') if state.get('owner') == task_id else None

    async def wait_for_retention(self,op,cap,timeout):
        """Suspend this command before dispatch. The device deadline starts after admission."""
        contract=(cap.metadata or {}).get('physical_contract') or {}
        world=self.world
        if not world or contract.get('device')!='ladder':return timeout
        key=op.task_id
        if getattr(op,'owner',None):
            op.owner.pop('checked_plate_release',None)
        grip=self.grip_operation(key,'ladder')
        relation=world.retention(key,grip) if grip else None
        if not relation and contract['role']=='cartesian':
            ref=world.pending_plate_retreat(key)
            if ref and ref.get('source_instance'):
                await world.check_plate_retreat(op,ref)
                op.owner['checked_plate_release']=ref['operation']
        if not relation or relation['monitor_status']=='LOST':return timeout
        episode=world.episode
        target=relation['subject']
        world.refresh()
        step=world.latest_device_step
        exposure=world.frames[step]['artifact_id']
        version=world.version
        owner=op.owner
        row=self.store.read(key)
        started=time.monotonic()
        budget=float(world.kernel.config.kernel.get('perception_wait_s',40.))
        if not math.isfinite(budget) or budget<=0:budget=0.
        duration=min(budget,row['deadline']-time.time())
        book=row.get('grasp_recovery',{})
        if book.get('active'):
            from agentic.kernel.services.physical_evidence import recovery_remaining
            duration=min(duration,recovery_remaining(book))
        deadline=started+duration
        def note(kind,**extra):
            with self.store.transaction() as db:
                self.store.event(db,key,'perception.'+kind,dict(operation_id=op.id,
                    capability=op.capability,node_id=op.source_node,episode_id=episode,
                    target=target,grip=grip,required_step=step,artifact=exposure,
                    requested_version=version,world_version=world.version,
                    observed_step=world.latest_perception_step,elapsed_s=time.monotonic()-started,
                    **extra))
        def blocked(reason):
            note('blocked',reason=reason)
            raise AgenticError('perception_blocked',reason,dict(command_may_have_been_sent=False,
                step=step,grip_operation=grip,target=target,episode=episode,reason=reason))
        def ready():
            if world.episode!=episode or world._ended:blocked('episode_changed_or_ended')
            live=world.retention(key,grip)
            if (not live or live['subject']!=target or world._grip_fence.get(key)!=grip
                    or self.grip_operation(key,'ladder')!=grip):
                blocked('grasp_changed')
            if live['monitor_status']=='LOST':
                note('failed',reason=live.get('reason'))
                raise AgenticError('precondition_failed','Grasp failed while awaiting perception',
                    dict(command_may_have_been_sent=False,grip_operation=grip,reason=live.get('reason')))
            if world.error or world.closing:blocked(world.error or 'perception_stopped')
            if world.latest_device_step!=step or world.robot.get('artifact_id')!=exposure:
                blocked('device_state_changed')
            return world.latest_perception_step==step and live.get('last_processed_step')==step

        sub=None
        try:
            if not ready():
                # Subscribe before the second read. Notifications are hints, never authorization.
                world.demand(step,op.capability)
                sub=world.subscribe(owner,{'retention.updated','episode.ended','perception.unavailable'})
                op.waiting_reason='perception_pending'
                world.kernel.scheduler.record(op)
                note('suspended',limit_s=duration)
                satisfied=ready()
                while not satisfied:
                    left=deadline-time.monotonic()
                    if left<=0:blocked('perception_timeout')
                    try:
                        event=await asyncio.wait_for(sub.queue.get(),left)
                    except asyncio.TimeoutError:
                        blocked('perception_timeout')
                    if event is None:blocked('subscription_closed')
                    if event.event_type=='episode.ended':blocked('episode_ended')
                    if event.event_type=='perception.unavailable':blocked('perception_unavailable')
                    if (event.episode_id!=episode or event.owner!=key or event.world_version<=version
                            or event.observed_step!=step or event.changes.get('artifact')!=exposure
                            or event.changes.get('grip')!=grip or event.changes.get('target')!=target):
                        continue
                    satisfied=ready()
                if time.monotonic()>=deadline:blocked('perception_timeout')
                note('resumed')
            await world.finish_grip_checks(key,time.time()+max(0.,deadline-time.monotonic()))
            if not ready():blocked('scene_changed_during_measurement')
            if op.capability=='robot.set_gripper':
                with self.store.connection() as db:
                    raw=db.execute('SELECT body FROM native_inputs WHERE id=?',(op.id,)).fetchone()
                if raw and json.loads(raw[0]).get('opening')==1:
                    try:
                        await asyncio.wait_for(world.check_plate_open(op,world.retention(key,grip)),
                                               max(0.,deadline-time.monotonic()))
                    except asyncio.TimeoutError:blocked('plate_overlap_timeout')
                    if not ready():blocked('scene_changed_during_open')
            if op.capability=='robot.move_tip':
                try:
                    await asyncio.wait_for(world.check_scene_changes(op,world.retention(key,grip),
                        contract['position_resolution_m']),max(0.,deadline-time.monotonic()))
                except asyncio.TimeoutError:blocked('scene_check_timeout')
                if not ready():blocked('scene_changed_during_check')
            remaining=row['deadline']-time.time()
            if remaining<=0:blocked('episode_deadline')
            # Scheduler rechecks the lease, then before() checks the current grip and exact segment.
            note('consumed',waited=sub is not None)
            return min(timeout,remaining) if timeout is not None else remaining
        finally:
            if sub:world.unsubscribe(sub.id)

    def _recovery_admission(self,db,op,params,state,effect):
        """Under the existing exclusive arm claim and the same durable transaction as the closure."""
        from agentic.kernel.services.physical_evidence import (measured_contact,recovery_book,
            reserve_grasp,recovery_remaining)
        world=self.world
        row=self.store.read(op.task_id,db)
        book=recovery_book(row,world.episode)
        active=book['active']
        reset=op.owner.get('reset_ref')
        if reset:
            grip=state.get('grip_operation')
            held=world.retention(op.task_id,grip)
            if (not active or active['stage']!='resetting' or reset!=active['ref'] or grip!=active['grip']
                    or op.owner.get('source')!='local_retreat' or not held or held['monitor_status']!='LOST'
                    or world._grip_fence.get(op.task_id)!=grip or world.error
                    or world.latest_perception_step!=world.latest_device_step
                    or op.owner.get('checked_frame')!=world.robot.get('artifact_id')
                    or op.owner.get('checked_params')!=params or recovery_remaining(book)<=0
                    or state.get('release_attempt') or not world.empty_for_reset(op.task_id,grip)
                    or book['failures'][grip]['release_blocked']):
                raise AgenticError('unsafe_reset','Recovery check expired or possible payload')
            if effect['role']=='cartesian':return True
            if effect['role']!='aperture' or params.get('opening')!=1.:
                raise AgenticError('unsafe_reset','Only checked reopen is permitted')
            state.update(verified=False,retention_pending=False)
            return False
        if active:
            if recovery_remaining(book)<=0:raise AgenticError('recovery_time_exhausted','Recovery deadline')
            if active['stage']!='retry':
                raise AgenticError('precondition_failed','Failed grip requires checked local reset',
                    dict(grip_operation=active['grip'],reason=book['failures'][active['grip']]['reason'],
                         command_may_have_been_sent=False))
        if effect['role']!='aperture' or params.get('opening')!=0.:return
        if state.get('owner'):
            raise AgenticError('duplicate_grip','Reconcile the prior closure first')
        history=[json.loads(r[0]) for r in db.execute(
            "SELECT body FROM native_operations WHERE acb=? AND json_extract(body,'$.capability') IN ('grasp.plan','robot.move_tip') ORDER BY rowid",
            (op.task_id,))]
        contact=measured_contact(history,time.time())
        if not contact:
            raise AgenticError('unbound_grip','Need measured contact on a current plan')
        plan,move,candidate=contact
        target=world.canonical(plan['result']['object_id'])
        if plan['id'] not in world.bindings or world.bindings[plan['id']]['owner_acb']!=op.task_id:
            raise AgenticError('unbound_grip','No owned source binding')
        reserve_grasp(book,target,op.id,candidate,plan['id'])
        row['revision']+=1
        db.execute('UPDATE parents SET revision=?,body=? WHERE id=?',(row['revision'],json.dumps(row),op.task_id))
        self.store.event(db,op.task_id,'grasp.reserved',dict(grip=op.id,target=target,
            candidate=candidate['candidate_id'],plan=plan['id'],attempt=len(book['attempts'][target])))

    def _missed_plate_open(self,op,state,monitor):
        """Only this opening may consume the live check. It cannot authorize any motion."""
        world=self.world
        frame=world.robot
        approval=monitor.get('plate_open') or {}
        miss=approval.get('missed_transport')
        if (not miss or state.get('plate_opening') or not (world.plate_hold(monitor)
                or (approval.get('plate_check') or {}).get('basis')=='registered_grip')
                or approval.get('operation')!=op.id or approval.get('owner_acb')!=op.task_id
                or approval.get('episode_id')!=world.episode or approval.get('step')!=world.latest_device_step
                or approval.get('observation_id')!=frame.get('artifact_id')
                or miss['motion']!=frame.get('operation_id') or miss['source']!=monitor['subject']
                or miss['grip']!=state['grip_operation'] or miss['destination']!=approval['destination_id']
                or state['position']!=frame['tcp_position_m']
                or approval['resume_from']['orientation_xyzw']!=frame['tcp_orientation_xyzw']):
            return False
        # permits_segment already checked the measured last motion, grip and bound
        # payload for this operation. The destination must still be that exact instance.
        dest=world.measurement(miss['destination'])
        check=approval['plate_check']
        threshold=float(world.kernel.config.vision.get('plate_release_overlap',.8))
        return bool(dest and dest['instance_id']==approval['destination_instance']
                    and dest['resource_handle']==approval['destination_handle']
                    and check['area_ok'] and check['overlap']>=threshold)

    def before(self,op,cap,params):
        effect=(cap.metadata or {}).get('physical_contract')
        if not effect:return
        checked=(getattr(op,'owner',None) or {}).get('sws_exposure')
        if checked and self.world and effect['device']=='ladder':
            self.world.refresh()
            if self.world._ended or self.world.error or checked!=self.world.robot.get('artifact_id'):
                raise AgenticError('scene_changed_since_observation','Scene advanced before checked dispatch',
                                   dict(command_may_have_been_sent=False))
        with self.store.transaction() as db:
            device=self.device_instance(effect['device'])
            state=self.state(db,device)
            if state.get('owner') and state['owner']!=op.task_id:
                raise AgenticError('payload_scope','Another ACB owns the outstanding physical effect',
                                   {'command_may_have_been_sent':False})
            if self.world and effect['device']=='ladder' and (getattr(op,'owner',None) or {}).get('agent_epoch'):
                if self._recovery_admission(db,op,params,state,effect):return
            if self.world and effect['device']=='ladder' and not state.get('owner'):
                pending=self.world.pending_plate_retreat(op.task_id)
                if effect['role']=='aperture' and params.get('opening')==1 and state.get('plate_released'):
                    raise AgenticError('pose_precondition','This plate release already completed',
                                       {'command_may_have_been_sent':False})
                if pending and (not pending['open_confirmed'] or effect['role']!='cartesian'
                                or not all(params.get(k)==pending['retreat'][k] for k in
                                           ('position_m','orientation_xyzw','speed_scale'))):
                    raise AgenticError('pose_precondition','Expected the checked plate retreat after opening',
                                       {'command_may_have_been_sent':False})
            if self.world and effect['device']=='ladder' and state.get('owner'):
                grip=state['grip_operation']
                monitor=self.world.retention(op.task_id,grip)
                opening=effect['role']=='aperture' and params.get('opening')==1
                if state.get('retention_failed') or (monitor and monitor['monitor_status']=='LOST'):
                    # Preserve the original explicit, empty-gripper reset. A possible
                    # other payload must not be dropped as a side effect of a FAIL.
                    if not (opening and not state.get('retention_pending') and not state.get('verified')):
                        raise AgenticError('precondition_failed','Confirmed grasp failure. Stop this attempt and recover safely.',
                            dict(command_may_have_been_sent=False,grip_operation=grip,
                                 reason=(monitor or {}).get('reason'),reobserve_before_replanning=True))
                elif monitor:
                    fresh=(not self.world.error and monitor['last_processed_step']==self.world.latest_device_step
                           and self.world.latest_perception_step==self.world.latest_device_step)
                    if not fresh or state.get('release_attempt'):
                        raise AgenticError('precondition_unknown','A current measured scene and active grip are required',
                            dict(command_may_have_been_sent=False,grip_operation=grip))
                    if effect['role']=='cartesian':
                        if not self.world.permits_segment(monitor,params):
                            raise AgenticError('pose_precondition',
                                'No checked segment from the measured TCP. Recheck the remaining route with placement.plan.',
                                dict(command_may_have_been_sent=False,grip_operation=grip,
                                     measured_position_m=self.world.robot.get('tcp_position_m'),recheck='placement.plan'))
                        return
                    if not opening or not self.world.permits_segment(monitor,params,release=True,operation=op.id):
                        raise AgenticError('pose_precondition','Opening requires the checked, reached release pose',
                                           {'command_may_have_been_sent':False})
                    if state.get('pose_unreached'):
                        if not self._missed_plate_open(op,state,monitor):
                            raise AgenticError('pose_precondition','Release pose was not reached',
                                               {'command_may_have_been_sent':False})
                        state['plate_opening']=op.id
                    state.update(verified=False)
                    self.save(db,device,state)
                    return
                elif state.get('verified'):
                    raise AgenticError('precondition_unknown','Missing current grasp binding',
                                       {'command_may_have_been_sent':False})
            if effect['role']=='aperture':
                if state.get('pose_unreached'):
                    raise AgenticError('pose_precondition','Gripper actuation requires a confirmed tip position after a missed movement',
                                       {'command_may_have_been_sent':False})
                if state.get('retention_pending') and params['opening']>state.get('opening',1):
                    raise AgenticError('precondition_unknown','Keep holding until retention or actual loss is confirmed',
                                       {'command_may_have_been_sent':False,'grip_operation':state['grip_operation']})
                if params['opening'] < state.get('opening',1):
                    for field in ('plate_released','release_attempt','evidence','verified_at','observed_at','observation_waypoint','retention_failed'):
                        state.pop(field,None)
                    state['retention_pending']=effect['device']=='ladder'
                    state.update(owner=op.task_id,verified=False,transport_needs_check=False,grip_operation=op.id,
                                 probe_origin=state.get('position'),probe_issued=False)
                    self.save(db,device,state)
                elif state.get('owner') and params['opening']>state.get('opening',1):
                    state.update(verified=False)
                    self.save(db,device,state)
            elif state.get('owner') and state.get('verified') and state.get('transport_needs_check'):
                position=state['position']
                axis=effect['inspection_axis']
                tolerance=effect.get('position_resolution_m',0.)
                if any(abs(params['position_m'][i]-position[i])>tolerance for i in range(3) if i!=axis):
                    raise AgenticError('precondition_unknown','Acquire fresh payload evidence before another lateral transfer',
                                       {'command_may_have_been_sent':False,'grip_operation':state['grip_operation']})
            elif state.get('owner') and not state.get('verified'):
                waypoint=state.get('observation_waypoint')
                if (waypoint and state.get('retention_pending') and not state.get('pose_unreached')
                        and not state.get('release_attempt') and all(params.get(k)==waypoint[k]
                        for k in ('position_m','orientation_xyzw','speed_scale'))):
                    state.pop('observation_waypoint')
                    self.save(db,device,state)
                    return
                pos=params['position_m']
                origin=state.get('probe_origin')
                axis=effect['inspection_axis']
                reference=origin if state.get('pose_unreached') else state.get('commanded_position',origin)
                lateral=[i for i in range(3) if i!=axis]
                exact=any(all(pos[i]==point[i] for i in lateral) for point in (origin,reference) if point)
                tolerance=effect.get('position_resolution_m',0.)
                near=origin and math.dist([pos[i] for i in lateral],[origin[i] for i in lateral])<=tolerance
                allowed=origin and not state.get('probe_issued') and pos[axis]>origin[axis] and (exact or near)
                if not allowed:
                    if state.get('release_attempt'):
                        raise AgenticError(
                            'precondition_unknown',
                            'The last opening command did not establish full release. If release is intended '
                            'and the current pose is safe, this device requires a full-open command with '
                            'opening=1 and target_reached=true. Verify object support separately. '
                            'If continued carrying is intended, obtain fresh payload evidence.',
                            {'command_may_have_been_sent': False, 'release_attempt': state['release_attempt'],
                             'grip_operation': state.get('grip_operation'), 'measured_position_m': state.get('position')})
                    raise AgenticError('precondition_unknown','Payload retention is unverified. A fresh observation and evidence.verify(effect="payload_held", target=...) can establish it.',
                                       {'command_may_have_been_sent':False,'grip_operation':state.get('grip_operation'),
                                        'measured_origin_m':origin,'inspection_axis':axis,'probe_issued':state.get('probe_issued')})
                if not exact:
                    state['inspection_request']={'id':op.id,'position_m':list(pos)}
                    params['position_m']=[pos[i] if i==axis else origin[i] for i in range(3)]
                state['probe_issued']=True
                self.save(db,device,state)

    def after(self,op,cap,params,result):
        effect=(cap.metadata or {}).get('physical_contract')
        if not effect:return
        if effect['role']=='cartesian':
            # Only the Kernel can bind a settled retreat to its confirmed opening.
            result.pop('plate_retreat_of',None)
            if effect['device']=='ladder' and result.get('reused'):
                return
        with self.store.transaction() as db:
            device=self.device_instance(effect['device'])
            state=self.state(db,device)
            if effect['role']=='cartesian':
                previous=state.get('position')
                release=(getattr(op,'owner',None) or {}).get('checked_plate_release')
                if (release and effect['device']=='ladder' and release==state.get('plate_released')
                        and not state.get('owner') and previous and result.get('command_completed')
                        and result.get('target_reached') is False and result.get('steps_used',0)>0
                        and result.get('termination_reason')=='settle_ended'
                        and result.get('rotation_error_rad',math.inf)<.10
                        and result.get('target_position_m')==params['position_m']
                        and math.dist(result['position_m'],params['position_m'])<math.dist(previous,params['position_m'])):
                    # Keep the measured miss, including pose_unreached. Only the
                    # post-release observation may proceed without exact arrival.
                    result['plate_retreat_of']=release
                requested=state.pop('inspection_request',{})
                if requested.get('id')==op.id:
                    result['executed_target_position_m']=list(params['position_m'])
                    result['target_position_m']=requested['position_m']
                    error=math.dist(result['position_m'],requested['position_m'])
                    result['translation_error_m']=error
                    result['target_reached']=result['target_reached'] and error<effect['position_resolution_m']
                monitor=(self.world and effect['device']=='ladder' and
                         self.world.retention(op.task_id,state.get('grip_operation')))
                if monitor:
                    state['transport_needs_check']=monitor['monitor_status']=='LOST'
                elif previous and state.get('verified') and effect.get('visual_retention_requires_inspection'):
                    axis=effect['inspection_axis']
                    if any(abs(previous[i]-result['position_m'][i])>effect['position_resolution_m'] for i in range(3) if i!=axis):
                        state['transport_needs_check']=True
                state.update(position=result['position_m'],commanded_position=params['position_m'],pose_unreached=result.get('target_reached') is False)
                if not monitor and state['pose_unreached'] and state.get('owner')==op.task_id and state.get('verified'):
                    state.update(verified=False,transport_needs_check=False,retention_invalidated_by=op.id,
                                 probe_origin=result['position_m'],probe_issued=False)
            elif params['opening']==1 and result.get('target_reached'):
                if state.get('owner') == op.task_id:
                    result['release_scope'] = 'cleared'
                    if self.world and effect['device']=='ladder':
                        held=self.world.retention(op.task_id,state.get('grip_operation')) or {}
                        approval=held.get('plate_open') or {}
                        if approval.get('operation')==op.id:
                            result['plate_retreat']=approval['retreat']
                state={k:v for k,v in state.items() if k in ('position','commanded_position')}
                if 'plate_retreat' in result:state['plate_released']=op.id
            elif (state.get('owner') == op.task_id and result.get('command_completed')
                  and (params['opening'] > state.get('opening', 1) or params['opening'] == 1)):
                state['release_attempt'] = {
                    'operation_id': op.id, 'commanded_opening': params['opening'],
                    'measured_opening': result['opening'], 'target_reached': result.get('target_reached'),
                    'stable': result.get('stable'), 'required_opening_for_release': 1}
                result['release_scope'] = 'outstanding'
                result['release_requirement'] = {'opening': 1, 'target_reached': True}
            if effect['role']=='aperture':state['opening']=result['opening']
            self.save(db,device,state)

    def confirm_retention(self,key,observation,observation_time,current_time,grip_id=None):
        with self.store.transaction() as db:
            owned=[(dev,json.loads(body)) for dev,body in db.execute('SELECT device,body FROM device_effects')]
            owned=[(dev,s) for dev,s in owned if s.get('owner')==key and
                   (grip_id is None or grip_id==s.get('grip_operation'))]
            if len(owned)!=1:return False
            for dev,state in owned:
                if state.get('retention_failed'):return False
                raw=db.execute('SELECT body FROM native_operations WHERE id=?',(state['grip_operation'],)).fetchone()
                if not raw:continue
                op=json.loads(raw[0])
                if op['finished_at'] is None or observation_time<op['finished_at']:continue
                # Any later command invalidates the image before committing this fact.
                other=[json.loads(r[0]) for r in db.execute('SELECT body FROM native_operations WHERE acb=?',(key,))]
                if any(o['kind']=='command' and o['started_at'] and o['started_at']>=observation_time
                       and not (o.get('result') or {}).get('reused') for o in other):continue
                if state.get('observed_at',0)>observation_time:continue
                state.pop('observation_waypoint',None)
                state.update(verified=True,evidence=observation,verified_at=current_time,transport_needs_check=False,
                             observed_at=observation_time,retention_pending=False)
                self.save(db,dev,state)
                return True
        return False

    def invalidate_retention(self,key,grip_id,*,uncertain=False,observed_at=None,observation_waypoint=None):
        if not grip_id:return
        with self.store.transaction() as db:
            for device,body in db.execute('SELECT device,body FROM device_effects').fetchall():
                state=json.loads(body)
                if state.get('owner')==key and state.get('grip_operation')==grip_id:
                    if observed_at is not None:
                        if state.get('observed_at',0)>observed_at:continue
                        state['observed_at']=observed_at
                    state.pop('observation_waypoint',None)
                    if observation_waypoint and uncertain and not state.get('pose_unreached') and state.get('probe_issued'):
                        if db.execute("SELECT 1 FROM native_operations WHERE acb=? AND "
                                      "json_extract(body,'$.kind')='command' AND json_extract(body,'$.started_at')>=? LIMIT 1",
                                      (key,observed_at)).fetchone():return False
                        state['observation_waypoint']=observation_waypoint
                    # An inconclusive view cannot revoke an earlier fact or authorize opening.
                    state['retention_pending']=uncertain
                    if not uncertain:
                        state.update(verified=False,transport_needs_check=False,retention_failed=True)
                    self.save(db,device,state)
                    return bool(state.get('observation_waypoint'))

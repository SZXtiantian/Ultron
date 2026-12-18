"""Root decisions use measured state. Physical dispatch remains in PlanningAgent."""
import json
import os
import re
import time
from ..acb.lease import require
from ...kernel.services.physical_evidence import recovery_book, recovery_limit, RECOVERY_LIMITS
from ...sdk.errors import AgenticError
from .gateway import Gateway, view
from .policy import motion, CARRY, OPEN, bind, dry_run, instruction, scene_input
from .runtime import Runtime


def collision_review(last,grip,robot):
    """A diagnostic for the existing Root recovery turn, never an authority."""
    last=last or {}
    review=last.get('collision_review') or {}
    if (last.get('status')=='REJECTED' and last.get('dispatch')=='NOT_SENT'
            and grip and review.get('grip')==grip and review.get('frame')
            and review['frame']==robot.get('artifact_id')
            and review.get('reason') in ('arm_collision','payload_collision','opening_collision')):
        return review


def outcome(op, grip=None):
    error=op.get('error') or {}
    details=error.get('details') or {}
    value=op.get('result') if isinstance(op.get('result'),dict) else {}
    state=op.get('state')
    sent=details.get('command_may_have_been_sent',value.get('command_may_have_been_sent'))
    physical=op.get('kind')=='command' and op['capability'].startswith('robot.')
    if not physical:
        dispatch='N/A'
    elif sent is False and not value.get('command_completed'):
        dispatch='NOT_SENT'
    elif value.get('command_completed'):
        dispatch='SENT'
    else:
        dispatch='POSSIBLE'
    status={'succeeded':'SUCCEEDED','failed':'FAILED','queued':'ACCEPTED','running':'ACCEPTED'}.get(state,'UNKNOWN')
    if dispatch=='NOT_SENT' and state=='failed':
        status='REJECTED'
    next_step='CONTINUE'
    if dispatch=='POSSIBLE':
        next_step='DEVICE_UNCERTAIN'
    elif status=='REJECTED':
        next_step='REPLAN_REQUIRED'
    elif value.get('status')=='UNKNOWN':
        next_step='WAITING_EVIDENCE'
    elif status in ('FAILED','UNKNOWN') or value.get('status')=='FAIL':
        next_step='RECOVERY_REQUIRED'
    owner=op.get('owner') or {}
    return dict(operation=op.get('id'),acb=op.get('task_id'),node=op.get('source_node'),
                capability=op['capability'],dispatch=dispatch,status=status,grip=grip,
                evidence=value.get('status'),reason=error.get('message') or value.get('reason'),
                code=error.get('code'),next=next_step,
                **({'collision_review':details['collision_review']} if dispatch=='NOT_SENT'
                   and physical and isinstance(details.get('collision_review'),dict) else {}),
                **{k:owner.get(k) for k in ('episode_id','agent_epoch','graph_revision','policy_revision')})


SUFFIX = """async def main(sdk, apps):
    sid = SOURCE
    dst = DESTINATION
    frame = await sdk.robot.snapshot()
    plan = await sdk.placement.plan(before=frame['artifact_id'],instance_id=sid,destination_id=dst)
    if plan.get('reason') != 'checked_remaining_path':
        return {'stage':'no_checked_remaining_path'}
    if plan.get('status') != 'PASS':
        return {'stage':'unavailable'}
    p = plan['operation_plan']""" + CARRY + OPEN


def after_open(ref, target, destination):
    """Consume the actual opening receipt once. Never generate another open."""
    key=ref['operation']
    if (not re.fullmatch('[0-9a-f]{32}',key) or not ref.get('open_confirmed')
            or ref['destination']!=destination or not ref.get('retreat')):
        raise ValueError('unconfirmed release')
    source=f"""async def main(sdk, apps):
    sid = SOURCE
    dst = DESTINATION
    op = await sdk.invoke('operation.read',id='{key}')
    opened = op['result']
    if not opened.get('plate_retreat'):
        return {{'stage':'retreat_missing'}}""" + motion('plate_retreat',name='opened') + """
    frame = await sdk.robot.snapshot()
    result = await sdk.evidence.verify(effect='supported_by',object_id=sid,destination_object_id=dst,artifact_id=frame['artifact_id'])
    return {'stage':'support','evidence':result}"""
    return bind(source,target,destination)


def next_action(row,grip,relation,uncertain,retreat,opening,*,bound_load=False):
    if uncertain:
        return 'DEVICE_UNCERTAIN'
    if row.get('grasp_recovery',{}).get('active'):
        return 'NATIVE_RECOVERY'
    if grip:
        if not relation or relation.get('grip_operation_id')!=grip:
            return 'SAFE_HOLD'
        if bound_load and relation.get('status') in ('PASS','UNKNOWN') and relation.get('monitor_status')!='LOST':
            return 'TRANSPORT'
        if relation.get('status')=='UNKNOWN':
            return 'WAITING_EVIDENCE'
        if relation.get('status')!='PASS' or relation.get('monitor_status')!='CONSISTENT':
            return 'SAFE_HOLD'
        return 'TRANSPORT'
    if retreat:
        return 'RELEASED_UNVERIFIED'
    return 'PICK' if opening is not None and opening>=.95 else 'SAFE_HOLD'


def defer_pick(row,target,operations,step):
    """A plan with no commanded action may become feasible after another placement."""
    if target in row['grasp_recovery']['completed']:return
    if target not in row['deferred']:row['deferred'].append(target)
    plans=[op for op in operations if op['capability']=='grasp.plan']
    if (len(plans)!=1 or any(op.get('kind')=='command' for op in operations)
            or plans[0]['state']!='succeeded'
            or (plans[0].get('result') or {}).get('reason')!='no_feasible_observed_transfer'
            or target in row['grasp_recovery']['attempts']):return
    row.setdefault('deferred_plans',{}).setdefault(target,dict(
        step=step,completed=sorted(row['grasp_recovery']['completed']),retried=False))


def retry_unplanned(row,remaining,step):
    """At most one retry, after verified physical progress. Never reset any limit."""
    book=row['grasp_recovery']
    for key,record in row.get('deferred_plans',{}).items():
        if (not record['retried'] and key in remaining and key in row['deferred']
                and key not in book['attempts'] and key not in book['blocked']
                and key not in book.get('return_visits',{})
                and step>record['step'] and set(book['completed'])-set(record['completed'])
                and not recovery_limit(book,key)):
            record['retried']=True
            row['deferred'].remove(key)
            return key


def remaining_order(order,remaining,eligible):
    # Reuse only the Root's ranking, never stale operations or plan arguments.
    if not order or not set(remaining).issubset(order):return
    return sorted((i for i in order if i in remaining),key=lambda i:i not in eligible)


def same_start(pending,grip,robot):
    if not pending or pending['grip']!=grip:return False
    return (pending.get('start')==robot.get('operation_id') or
            pending.get('position')==robot.get('tcp_position_m') and
            pending.get('orientation')==robot.get('tcp_orientation_xyzw'))


class Supervisor:
    def __init__(self,manager,key,lease):
        self.manager,self.key,self.lease=manager,key,lease
        self.store,self.kernel,self.agent=manager.store,manager.kernel,manager.agent
        self.world=self.kernel.world
        if getattr(self.world,'minimal_ladder',False):
            self.world.minimal_owner=key
        self.minimal=bool(getattr(self.world,'minimal_ladder',False) and self.world.minimal_trial(key))
        self.rt=Runtime(self.store,key,lease,os.environ['ULTRON_HARNESS_BUILD'])
        self.state={}
        Gateway(self.rt,self.kernel,lambda row:self.state)

    def edit(self):
        return self.store.edit(self.key,lease=self.lease)

    def stop(self,reason,status='WAITING_HUMAN'):
        with self.edit() as (db,r):
            r.update(status=status,error=None if status=='SUCCEEDED' else dict(code=reason))
            self.store.event(db,self.key,'harness.stopped',dict(reason=reason,status=status,
                             step=self.world.latest_device_step))

    async def call(self,name,**params):
        row=self.rt.row()
        return await self.agent.call(row,self.agent.owner(row,call='harness-'+name),name,params)

    async def initialize(self):
        row=self.rt.row()
        if row.get('harness_episode'):
            if row['harness_episode']!=self.world.episode:
                raise AgenticError('stale_attempt','Different physical episode')
            return
        snap=await self.call('robot.snapshot')
        await self.call('world.register',artifact_id=snap['artifact_id'],categories=row['categories'])
        scene=await self.call('world.read',artifact_id=snap['artifact_id'])
        state=scene_input(scene,row['current_goal'],0)
        if len(state['remaining'])!=row['expected_count']:
            raise ValueError('unresolved initial goal set')
        if self.minimal:
            initial={i:self.world.measurement(i) for i in state['remaining']}
            contract=self.kernel.catalog.get('robot.move_tip').metadata['physical_contract']
        with self.edit() as (db,r):
            r.update(harness_episode=scene['episode_id'],targets=state['remaining'],
                     destination=state['destination'],deferred=[],handled=[],active_target=None)
            book=recovery_book(r,scene['episode_id'])
            if self.minimal:
                book.update(initial_views=initial,pose_resolution=contract['position_resolution_m'],
                            deferred={},return_visits={})
            book['destinations']=dict.fromkeys(r['targets'],r['destination'])
            self.store.event(db,self.key,'harness.initial',state)

    def revisit(self,row,remaining):
        # Reuse the existing evidence-change test, only with an empty hand.
        from ..acb.planning import revisit_transfer
        book=row['grasp_recovery']
        w=self.world
        views={i:w.measurement(i) for i in remaining}
        plate=w.measurement(row['destination'])
        for sid in remaining:
            if sid not in row['deferred']:continue
            why=revisit_transfer(book,sid,views,plate,w.robot)
            if why:
                with self.edit() as (db,r):
                    r['grasp_recovery']['return_visits'][sid]=dict(step=w.latest_device_step,reason=why)
                    r['deferred'].remove(sid)
                    self.store.event(db,self.key,'harness.revisit',dict(target=sid,reason=why))
                return sid

    def record(self,grip):
        ops=self.agent.history(self.key)
        with self.edit() as (db,r):
            for o in ops:
                if o['id'] in r['handled'] or o['state'] not in ('failed','succeeded','cancelled','unknown'):
                    continue
                item=outcome(o,grip)
                item.update(target=r['active_target'],step=self.world.latest_device_step,
                            observed=self.world.latest_perception_step,scene=self.world.version,
                            agent=r['agent_id'],receipt_ref=o['id'],budget_scope=self.key,
                            robot_ref=self.world.robot.get('artifact_id'))
                self.store.event(db,self.key,'harness.outcome',item)
                r['handled'].append(o['id'])
                if o['kind']=='command' or o['capability']=='evidence.verify':
                    r['last_outcome']=item
                if item['next']=='DEVICE_UNCERTAIN':
                    r['unresolved_device']=o['id']
            return r

    async def request(self,prompt,template=None):
        for _ in range(RECOVERY_LIMITS['stalls']):
            try:
                answer=await self.rt.run(prompt)
            except AgenticError as exc:
                if exc.code!='invalid_root_reply' and not (self.minimal and
                        exc.code in ('RuntimeError','TimeoutError','harness_incomplete')):
                    raise
                continue
            try:
                value=json.loads(answer['reply'])
                if template is not None:
                    if not isinstance(value,dict) or set(value)!={'order','reason'}:
                        continue
                    value=dict(template,**value)
                    dry_run(self.kernel,value,self.state,'root')
                    if value['order'][0] not in self.state['eligible']:
                        continue
                elif self.state.get('review_collision'):
                    if (not isinstance(value,dict) or set(value)!={'action','assessment'}
                            or value['action'] not in ('transport','hold')
                            or value['assessment'] not in ('possible_self_return','possible_obstacle','uncertain')):
                        continue
                elif value not in ({'action':'transport'},{'action':'hold'}):
                    continue
                return value
            except (TypeError,ValueError):
                pass
        raise AgenticError('execution_no_progress','Invalid proposal twice')


    async def review_transport(self,grip):
        # Legacy mode can still ask Root for collision advice.
        w=self.world
        review=collision_review(self.state['last'],grip,w.robot)
        prompt='Holding payload. Return only {"action":"transport"} to request a new checked suffix or {"action":"hold"}. Do not repeat a release.'
        if review:
            self.state['review_collision']=review
            prompt=('Assess review_collision. Return only JSON with assessment '
                    '(possible_self_return, possible_obstacle or uncertain) and action '
                    '(transport or hold). Point count is for the first blocking link only. '
                    'Surface distances refer to the tested pose, not penetration depth. '
                    'Counts cannot establish identity or safety. Without evidence use uncertain. '
                    'Transport requests a new independently checked plan, never a bypass. '
                    'Hold if even replanning is inappropriate. Do not repeat the rejected move.')
        decision=await self.request(prompt)
        if review:
            with self.edit() as (db,r):
                self.store.event(db,self.key,'harness.collision_review',
                    dict(operation=self.state['last']['operation'],evidence=review,decision=decision))
        return decision

    def begin_suffix(self,row,grip,sid):
        w=self.world
        with self.edit() as (_,r):
            r['transport_request']=dict(grip=grip,target=sid,destination=row['destination'],
                stage='transport',since=time.time(),position=w.robot.get('tcp_position_m'),
                orientation=w.robot.get('tcp_orientation_xyzw'),episode=w.episode,
                epoch=self.lease[1],start=w.robot['operation_id'])

    def finish_suffix(self,row):
        pending=row.get('transport_request')
        if not pending or 'finished' in pending:return row
        with self.edit() as (_,r):
            end=time.time()
            r['transport_request']['finished']=end
            r['grasp_recovery']['elapsed']+=max(0,end-pending['since'])
        return self.rt.row()

    def available(self,row,remaining):
        w=self.world
        book=row['grasp_recovery']
        fresh=[i for i in remaining if i not in row['deferred'] and i not in book['blocked']]
        if fresh:return fresh
        if self.minimal:
            again=self.revisit(row,remaining)
            if again:return [again]
        with self.edit() as (db,r):
            retry=retry_unplanned(r,remaining,w.latest_device_step)
            if retry:
                self.store.event(db,self.key,'harness.retry_plan',dict(target=retry,step=w.latest_device_step))
        return [retry] if retry else []

    async def pick(self,row,remaining,available):
        # Root supplies priorities once. Rebind the segment to the current scene.
        w=self.world
        template=json.loads(instruction(self.state))['schema']
        order=remaining_order(row.get('root_order'),remaining,available) if self.minimal else None
        if not order:
            decision=await self.request(
                'Return only JSON {"order":["id",...],"reason":"short justification"}. '
                'Order every remaining ID exactly once for transfer to destination. '
                'First must be eligible. Consider stability, space, drift and travel. '
                'Keep deferred IDs last. Never invent measurements.',template)
        else:
            decision=dict(template,order=order,reason='Remaining Root priorities')
        if self.minimal and hasattr(self.manager,'prioritize'):
            ranked=[i for i in decision['order'] if i in available]
            current={i:w.measurement(i) for i in ranked}
            first,margin=self.manager.prioritize(ranked,row['grasp_recovery'],current,not order)
            if first!=ranked[0]:
                with self.store.transaction() as db:
                    self.store.event(db,self.key,'harness.priority',dict(
                        step=w.latest_device_step,prior=ranked[0],target=first,margin_m=margin))
                decision=dict(decision,order=[first]+[i for i in decision['order'] if i!=first],
                              reason='Update Root order for measured drift or support margin')
        source=dry_run(self.kernel,decision,self.state,'root')['source']
        return decision['order'][0],source,decision

    async def dispatch(self,row,action,sid,source,decision):
        w=self.world
        with self.edit() as (db,r):
            if r['graph_revision']!=row['graph_revision']:
                raise AgenticError('conflict','stale proposal')
            if self.minimal and action=='PICK':
                r['root_order']=decision['order']
            r.update(active_target=sid,agent_turn=r['agent_turn']+1)
            self.store.event(db,self.key,'harness.proposal',dict(target=sid,action=action,
                base=row['graph_revision'],proposal=decision,source=source))
        graph=self.kernel.graphs.get(self.key)
        invalid=[k for k,v in graph.states.items() if v in ('FAILED','CANCELLED','WAITING_EVIDENCE')] if graph else []
        before={o['id'] for o in self.agent.history(self.key)}
        await self.agent.execute(self.rt.row(),self.lease,dict(source=source,invalidate=invalid))
        issued=[o for o in self.agent.history(self.key) if o['id'] not in before]
        if self.minimal and (w._ended or self.kernel.effects.grip_operation(self.key,'ladder')):
            return
        remaining=row['targets']
        evidence=None
        if self.minimal and not self.kernel.effects.grip_operation(self.key,'ladder'):
            from ..acb.planning import transfer_evidence
            views={i:w.measurement(i) for i in remaining}
            why=next((o['result'].get('reason') for o in reversed(issued)
                      if o['capability']=='evidence.verify' and (o.get('result') or {}).get('status')=='FAIL'),
                     'pose_precondition')
            evidence=transfer_evidence(sid,views,w.robot,why)
            if why=='plate_outside':
                release=w.plate_receipt(self.key,sid,row['destination'])
                if release and release.get('open_confirmed'):
                    evidence.update(step=release['step'],center=release['origin']['position_m'])
        with self.edit() as (_,r):
            if evidence and sid not in r['grasp_recovery']['completed']:
                r['grasp_recovery']['deferred'][sid]=evidence
            r['agent_phase']='PLANNING'
            defer_pick(r,sid,issued,w.latest_device_step)

    async def run(self):
        with self.edit() as (_,r):
            r.update(status='RUNNING',agent_phase='PLANNING')
        try:
            await self.initialize()
            await self.rt.start()
            await self.execute_remaining()
        finally:
            await self.rt.dispose()

    async def execute_remaining(self):
        w=self.world
        stale=0
        while True:
            row=self.rt.row()
            if w._ended:
                event=w.terminal_event(self.key)
                if event:return await self.agent.finish_episode(self.key,self.lease,event)
                return self.stop('episode_ended','FAILED')
            if row['harness_episode']!=w.episode:return self.stop('episode_changed')
            await w.require_current(row,'transfer.select')
            grip=self.kernel.effects.grip_operation(self.key,'ladder')
            rel=w.retention(self.key,grip) if grip else None
            row=self.finish_suffix(self.record(grip))
            graph=self.kernel.graphs.get(self.key)
            unsafe=(row.get('unresolved_device') or self.kernel.scheduler.resources.quarantined
                    or (graph and 'UNKNOWN' in graph.states.values()))
            ref=w.pending_plate_retreat(self.key)
            action=next_action(row,grip,rel,unsafe,ref,w.robot.get('gripper_opening'),
                               bound_load=self.minimal and rel and rel.get('owner_acb')==self.key and w._carrying(rel))
            if action=='NATIVE_RECOVERY':
                await self.agent._recover(row,self.lease)
                if self.store.read(self.key)['status']!='RUNNING':return
                continue
            if action=='WAITING_EVIDENCE':
                if row.get('probe_grip')==grip:return self.stop('held_unknown')
                with self.edit() as (_,r):r['probe_grip']=grip
                await self.call('evidence.verify',effect='payload_held',object_id=rel['subject'])
                continue
            dst=row['destination']
            book=row['grasp_recovery']
            done={k for k,v in book['completed'].items() if v['destination']==dst}
            remaining=[i for i in row['targets'] if i not in done]
            if action=='RELEASED_UNVERIFIED':
                sid=row['active_target']
                if (not sid or sid not in row['targets'] or not ref.get('open_confirmed')
                        or row.get('retreat_attempt')==ref['operation'] or ref.get('destination')!=dst
                        or not any(r.get('subject')==sid and r.get('plate_release')==ref for r in w.relations.values())):
                    return self.stop('release_requires_reconciliation')
                source=after_open(ref,sid,dst)
                with self.edit() as (db,r):
                    r['retreat_attempt']=ref['operation']
                    self.store.event(db,self.key,'harness.retreat',dict(ref=ref['operation'],target=sid))
                await self.dispatch(row,action,sid,source,dict(action='retreat'))
                continue
            if action not in ('PICK','TRANSPORT'):return self.stop(action)
            if action=='PICK' and not remaining:return self.stop('verified_all','SUCCEEDED')

            # A bound grip needs only its own destination and an actual start.
            # Do not require the rest of the scene to be fully recognized.
            version,step=w.version,w.latest_device_step
            if action=='PICK' or not self.minimal:
                scene=view(self.kernel,row,'world.read')
                self.state=scene_input(scene,row['current_goal'],row['graph_revision'])
                self.state.update(remaining=remaining,done=sorted(done),action=action,
                                  last=row.get('last_outcome'),deferred=row['deferred'],grip=grip)
                if self.state['destination']!=dst:return self.stop('destination_changed')
            if action=='TRANSPORT':
                sid=rel['subject']
                pending=row.get('transport_request')
                repeated=(same_start(pending,grip,w.robot) if self.minimal else pending and pending['grip']==grip)
                if sid not in remaining or repeated:return self.stop('no_checked_remaining_path')
                limit=recovery_limit(book,sid)
                if limit and (not self.minimal or limit=='recovery_time_exhausted'):return self.stop(limit)
                decision={'action':'transport'} if self.minimal else await self.review_transport(grip)
                if decision['action']!='transport':return self.stop('safe_hold')
                source=bind(SUFFIX,sid,dst)
            else:
                available=self.available(row,remaining)
                if not available:return self.stop('independent_goals_exhausted')
                self.state['eligible']=available
                sid,source,decision=await self.pick(row,remaining,available)
                if sid not in available:return self.stop('ineligible_target')
            if (version,step)!=(w.version,w.latest_device_step):
                stale+=1
                if not self.minimal or stale>=RECOVERY_LIMITS['stalls']:return self.stop('scene_changed')
                continue
            stale=0
            if action=='TRANSPORT':self.begin_suffix(row,grip,sid)
            await self.dispatch(row,action,sid,source,decision)

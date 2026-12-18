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


def next_action(row,grip,relation,uncertain,retreat,opening):
    if uncertain:
        return 'DEVICE_UNCERTAIN'
    if row.get('grasp_recovery',{}).get('active'):
        return 'NATIVE_RECOVERY'
    if grip:
        if not relation or relation.get('grip_operation_id')!=grip:
            return 'SAFE_HOLD'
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
                and step>record['step'] and set(book['completed'])-set(record['completed'])
                and not recovery_limit(book,key)):
            record['retried']=True
            row['deferred'].remove(key)
            return key


class Supervisor:
    def __init__(self,manager,key,lease):
        self.manager,self.key,self.lease=manager,key,lease
        self.store,self.kernel,self.agent=manager.store,manager.kernel,manager.agent
        self.world=self.kernel.world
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
        with self.edit() as (db,r):
            r.update(harness_episode=scene['episode_id'],targets=state['remaining'],
                     destination=state['destination'],deferred=[],handled=[],active_target=None)
            book=recovery_book(r,scene['episode_id'])
            book['destinations']=dict.fromkeys(r['targets'],r['destination'])
            self.store.event(db,self.key,'harness.initial',state)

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
                if exc.code!='invalid_root_reply':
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

    async def run(self):
        with self.edit() as (_,r):
            r.update(status='RUNNING',agent_phase='PLANNING')
        try:
            await self.initialize()
            await self.rt.start()
            while True:
                row=self.rt.row()
                w=self.world
                if w._ended:
                    event=w.terminal_event(self.key)
                    if event:
                        return await self.agent.finish_episode(self.key,self.lease,event)
                    return self.stop('episode_ended','FAILED')
                if row['harness_episode']!=w.episode:
                    return self.stop('episode_changed')
                await w.require_current(row,'transfer.select')
                grip=self.kernel.effects.grip_operation(self.key,'ladder')
                rel=w.retention(self.key,grip) if grip else None
                row=self.record(grip)
                pending=row.get('transport_request')
                if pending and 'finished' not in pending:
                    with self.edit() as (_,r):
                        end=time.time()
                        r['transport_request']['finished']=end
                        r['grasp_recovery']['elapsed']+=max(0,end-pending['since'])
                    row=self.rt.row()
                graph=self.kernel.graphs.get(self.key)
                unsafe=(row.get('unresolved_device') or self.kernel.scheduler.resources.quarantined
                        or (graph and 'UNKNOWN' in graph.states.values()))
                action=next_action(row,grip,rel,unsafe,w.pending_plate_retreat(self.key),
                                   w.robot.get('gripper_opening'))
                if action=='RELEASED_UNVERIFIED':
                    ref=w.pending_plate_retreat(self.key)
                    sid=row['active_target']
                    if (not sid or sid not in row['targets'] or not ref.get('open_confirmed')
                            or row.get('retreat_attempt')==ref['operation']
                            or ref.get('destination')!=row['destination']
                            or not any(r.get('subject')==sid and r.get('plate_release')==ref
                                       for r in w.relations.values())):
                        return self.stop('release_requires_reconciliation')
                    source=after_open(ref,sid,row['destination'])
                    with self.edit() as (db,r):
                        r['retreat_attempt']=ref['operation']
                        self.store.event(db,self.key,'harness.retreat',dict(ref=ref['operation'],target=sid))
                    await self.agent.execute(self.rt.row(),self.lease,dict(source=source))
                    continue
                if action=='NATIVE_RECOVERY':
                    await self.agent._recover(row,self.lease)
                    if self.store.read(self.key)['status']!='RUNNING':
                        return
                    continue
                if action=='WAITING_EVIDENCE':
                    if row.get('probe_grip')==grip:
                        return self.stop('held_unknown')
                    with self.edit() as (_,r):
                        r['probe_grip']=grip
                    await self.call('evidence.verify',effect='payload_held',object_id=rel['subject'])
                    continue
                if action not in ('PICK','TRANSPORT'):
                    return self.stop(action)
                book=row['grasp_recovery']
                done={k for k,v in book['completed'].items() if v['destination']==row['destination']}
                remaining=[i for i in row['targets'] if i not in done]
                if not remaining and action=='PICK':
                    return self.stop('verified_all','SUCCEEDED')
                scene=view(self.kernel,row,'world.read')
                self.state=scene_input(scene,row['current_goal'],row['graph_revision'])
                self.state.update(remaining=remaining,done=sorted(done),action=action,
                    last=row.get('last_outcome'),deferred=row['deferred'],grip=grip)
                if self.state['destination']!=row['destination']:
                    return self.stop('destination_changed')
                if action=='TRANSPORT':
                    sid=rel['subject']
                    if sid not in remaining or row.get('transport_request',{}).get('grip')==grip:
                        return self.stop('no_checked_remaining_path')
                    if recovery_limit(book,sid):
                        return self.stop(recovery_limit(book,sid))
                    with self.edit() as (_,r):
                        r['transport_request']=dict(grip=grip,target=sid,destination=row['destination'],
                            stage='transport',since=time.time(),
                            episode=w.episode,epoch=self.lease[1],start=w.robot['operation_id'])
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
                    if decision['action']!='transport':
                        return self.stop('safe_hold')
                    source=bind(SUFFIX,sid,row['destination'])
                else:
                    available=[i for i in remaining if i not in row['deferred'] and i not in book['blocked']]
                    if not available:
                        with self.edit() as (db,r):
                            retry=retry_unplanned(r,remaining,w.latest_device_step)
                            if retry:
                                self.store.event(db,self.key,'harness.retry_plan',
                                                 dict(target=retry,step=w.latest_device_step))
                        if retry:continue
                        return self.stop('independent_goals_exhausted')
                    self.state['eligible']=available
                    template=json.loads(instruction(self.state))['schema']
                    decision=await self.request(
                        'Return only JSON {"order":["id",...],"reason":"short justification"}. '
                        'Order every remaining ID exactly once for transfer to destination. '
                        'First must be eligible. Consider stability, space, drift and travel. '
                        'Keep deferred IDs last. Never invent measurements.',template)
                    checked=dry_run(self.kernel,decision,self.state,'root')
                    sid=decision['order'][0]
                    if sid not in available:
                        return self.stop('ineligible_target')
                    source=checked['source']
                if w.version!=scene['latest_state_version'] or w.latest_device_step!=scene['latest_device_step']:
                    return self.stop('scene_changed')
                with self.edit() as (db,r):
                    if r['graph_revision']!=row['graph_revision']:
                        raise AgenticError('conflict','stale proposal')
                    r.update(active_target=sid,agent_turn=r['agent_turn']+1)
                    self.store.event(db,self.key,'harness.proposal',dict(target=sid,action=action,
                        base=row['graph_revision'],proposal=decision,source=source))
                invalid=[k for k,v in graph.states.items() if v in ('FAILED','CANCELLED','WAITING_EVIDENCE')] if graph else []
                before={o['id'] for o in self.agent.history(self.key)}
                await self.agent.execute(self.rt.row(),self.lease,dict(source=source,invalidate=invalid))
                issued=[o for o in self.agent.history(self.key) if o['id'] not in before]
                with self.edit() as (_,r):
                    r['agent_phase']='PLANNING'
                    defer_pick(r,sid,issued,w.latest_device_step)
        finally:
            await self.rt.dispose()

"""One durable planning context per ACB. The Kernel owns every external call."""
import asyncio
import math
import json
import time
from agentic.execution.native_ir import compile_graph
from agentic.kernel.identity import verifying_evidence
from agentic.kernel.taskgraph import TaskGraph, STOP
from agentic.sdk.errors import AgenticError
from .ledger import exhausted, remaining, charge

BOOTSTRAP = """You are Ultron's Planning Agent. Preserve the user's original goal and constraints.
Decide what information and actions are needed from the actual history. Respond with one JSON decision.
SYSTEM_CALL: {"action":"SYSTEM_CALL","calls":[{"id":"unique call ID","name":"registered capability name","params":{}}]}.
The discovery tools are capability.search(query), capability.describe(name), skill.search(query), skill.load(id).
The initial registered_sdk already describes callable SDK signatures and result fields. Request discovery
only when information is missing. A requested camera observation returns a real image in the following
planning turn. You can inspect it directly. Budget includes all explicit vision questions and verifications. Invoke independent tools together. Use registered names and parameters only. Camera results can carry real images.
POLICY_SUBMIT or POLICY_REVISE: include "source" with complete Python async def main(sdk, apps).
Use await sdk.<domain>.<method>(...), await sdk.invoke("registered.name", keyword=value), explicit sdk.submit/after/wait, assignments,
lists, dicts, if and return. Native local scalar arithmetic supports +, - and bounded numeric multiplication.
Use dictionary keys from returns in the registered SDK metadata. No imports, while, unbounded loops or arbitrary Python methods.
Native Policies may use a top-level for over 1-32 distinct literal string IDs, inline or in an unchanged local list.
No nested loops, break, continue, for-else, comprehensions, range or helper functions. Early return exits the whole Policy. Camera images in llm.chat use {"type":"image_artifact","artifact_id":id}.
A short observation policy may return an image to your next planning turn. Independent model calls count
against the same budget. Follow the input schemas and physical contracts of the capabilities you use.
Use measured geometry, validate target identity and guard dependent physical
effects with observed evidence. Never replay an unknown physical command. A successful command only proves its
declared result. At revision retain valid history. "invalidate" lists obsolete node IDs. Optional "preserve" maps new node IDs to original nodes with equivalent semantics and valid inputs.
Budget model calls and tokens for the entire task, including final evidence and failure recovery. Combine dependent calls
in one SDK policy when possible. When you have an image and sufficient information, submit the remaining
program together; it can bind named regions and use their live outputs inside the DAG. Use the default multi-source effect verifier when evidence is uncertain. Omit methods to permit scheduled visual inference after inconclusive geometry. UNKNOWN calls for supplementary evidence while preserving the physical state. Check measured motion receipts, preserve the relevant
before/after observations and gate all dependent actions on PASS. Closure proves only a gripper command.
If a prerequisite fails, stop that dependent path, including later attempts on another target that
assume the device is free. Supply evidence for the original goal after the final physical change.
For COMPLETE supply "evidence" as an array of successful observation operation IDs and "answer".
After a confirmed failure obtain a fresh snapshot after any necessary legal reopen/retreat, locate the persistent object_id and destination in that frame,
and bind those returned instance IDs and artifact_id directly to grasp.plan. Bind returned plan fields directly to movement calls. Each named pose contains position_m, orientation_xyzw and speed_scale. Use the selected inspection, transit, release and retreat fields, including their orientations. Use optional clearance only when present. The planner-recommended waypoints and original receipt remain readable by operation ID.
Across revisions you may read an owned plan by await sdk.invoke("operation.read",id=...) and use its ["result"].
After any motion snapshot again before asking for new geometry. Historical frame IDs remain valid only for verification before/after comparisons.
On confirmed failure, unless a retreat is necessary, obtain a new frame after a safe reopen. Select a feasible contact from the current measured pose. Preserve object_id and verified subgoals.
Use actual device termination and control_horizon. Do not forecast or reserve physical steps for transfers or retries. While the episode is active, continue with feasible, authorized operations even near its end. Stop motion on termination or at the actual horizon.
Avoid redundant commands when the measured gripper opening already satisfies the next stage. Read the bound device's effect requirements. A held check on a device requiring inspection needs an acknowledged inspection displacement after closure and a subsequent image; checking before that displacement cannot establish retention.
If holding is confirmed but a motion missed, repair only the remaining path. For LADDER keep the gripper closed during uncertain transport and follow the checked route while the monitor collects evidence.
Use the pose angles returned with each candidate or waypoint. You can request verification of a relation
on a fresh image with earlier tracked IDs. Uncertain identities need new measurements.
For physical changes use evidence.verify with a fresh observation_id or artifact_id. An optional predicate checks an intermediate effect. WAIT or ASK_USER takes "reason". ABORT requires "reason".
You may continue discovery, repair a failed plan, or request missing evidence within the available budget.
If the simulator disconnects during a motion, keep motion uncertainty and isolation. Request evidence.terminal_frame;
if a post-command frame is available, request evidence.verify on that artifact with no intermediate effect for the original user goal. If the final view is occluded, evidence.terminal_frame(view='sequence') can supply the final command's public RGB sequence. Keep uncertainty when the view cannot establish the goal.
All inference and effects go through Kernel operations. Do not invent devices, operations, measurements or facts."""


LADDER_POLICY = """For LADDER use only SDK calls in your own Python Policy. Plan each transfer from a fresh snapshot and its source and destination instance IDs.
Always plan a complete transfer including the destination before picking up. Never omit the destination, even if a request failed. Never close for a transfer without a checked operation_plan. When grasp.plan returns PASS, use its operation_plan immediately. Use position_m, orientation_xyzw, speed_scale of each waypoint with robot.move_tip. Require target_reached before using the next planned waypoint. If inspection completed and actually lifted but missed its setpoint, still verify payload_held. On PASS or UNKNOWN there, use a fresh checked path from the measured pose before any transfer. Never continue the original route from a missed pose. If path.get("approach_via") is present, first execute that exact intermediate robot.move_tip and check target_reached before approach. Never shortcut this path. Follow approach, contact, close with robot.set_gripper(opening=0, settle_steps=path["close_steps"]), then inspection in one policy. Capture robot.snapshot() at contact before closing and again after closure before lifting. These two passive views are automatically joined to the lift verification. No model turn or re-localization between actions. A stable command_completed closure can stop on the object without target_reached. No routine confirm_stationary or intervening re-localization. Do not open an already open gripper.
After lift use evidence.verify(effect="payload_held", object_id=source_id) to read SWS retention. The Kernel binds the actual grip and observations. UNKNOWN is inconclusive. Keep closed and continue checked transport while monitoring, even without a prior PASS. Do not re-query the same scene. Never reopen merely because the target is hidden. On explicit FAIL or a confirmed loss rejection, stop this attempt. If another payload is possible keep closed and report the blocker. After confirmed loss and a safe reset, reobserve and use recovery_from with a different candidate.
For non-plate destinations after a measured lift, if no failure is confirmed and a checked route is missing or invalid, use sdk.placement.plan(before=current_artifact_id,instance_id=source_id,destination_id=dest_id) for a new operation_plan bound to this grip. Do not repeat pickup.
On PASS or UNKNOWN follow clearance if present and transit, without repeated semantic checks during normal transport. For path.get("place_on_support"), after reached transit execute the checked path["release"] with robot.move_tip, then require target_reached before robot.set_gripper(opening=1.0, settle_steps=path["open_steps"]). Never open at transit on these plans. If either waypoint is missed, hold closed and report the blocker. For legacy plate_destination paths without place_on_support, open at reached transit. The Kernel checks the live plate on opening. If denied keep closed.
The following missed-carry branch applies only to legacy plate paths without place_on_support. If clearance or transit returns command_completed=True and target_reached=False while held_by remains PASS, keep the current grip_operation_id and use the receipt's measured TCP. Never replay the old transit or any missed coordinates, retry pickup, or abort just because the waypoint was missed. On revision resume at this branch. Use the persistent source and plate object IDs:
current = await sdk.robot.snapshot()
place = await sdk.placement.plan(before=current["artifact_id"], instance_id=source_id, destination_id=plate_id)
check = place.get("plate_check") or {}
if place.get("status") == "PASS" and place.get("reason") == "plate_open" and check.get("area_ok") and check["overlap"] >= 0.80:
    opened = await sdk.robot.set_gripper(opening=1.0, settle_steps=path["open_steps"])
Open immediately there without descent or another motion. Otherwise keep closed. Only a NEW checked remaining route bound to this measured TCP and grip may be used. If none is returned, exit with the placement blocker, without retrying the old path.
After confirmed opening on either plate branch, use only the returned plate_retreat waypoint for robot.move_tip, then verify supported_by. Do not repeat open or retreat. Only for other destinations, move to the checked release waypoint and use robot.set_gripper(opening=1.0, settle_steps=path["open_steps"]), check full release, use retreat, then verify supported_by with the fresh image and that source and destination IDs. Opening alone is not placement. Check the object separated from the fingers and came to rest on the region using fresh world state and supported_by. Allow adjacent or stacked objects if the goal is satisfied. Recheck prior goals on the new view before finishing. If a drop missed, reobserve that object and request a fresh full plan with retry_release=True for another interior site. Preserve verified progress. Never use another object's evidence.
For plan = grasp_result["operation_plan"], use these required top-level fields exactly at the separate close and release stages:
close = await sdk.robot.set_gripper(opening=0.0, settle_steps=plan["close_steps"])
opened = await sdk.robot.set_gripper(opening=1.0, settle_steps=plan["open_steps"])
Never substitute a control subdictionary, literal delay or fallback count. On revision preserve completed DAG nodes. Read the owned operation receipt with operation.read and resume after a reached waypoint if no physical command intervened and measured pose still matches. A reused state read refers to source_operation_id and consumes no control steps."""


def message(value,images=()):
    content=json.dumps(value,ensure_ascii=False)
    if images:
        content=[{'type':'text','text':content},*[{'type':'image_artifact','artifact_id':i} for i in images]]
    return {'role':'user','content':content}


def parse_decision(content):
    import re
    text=content.strip()
    fence=re.fullmatch(r"```(?:json)?\s*\n(.*?)\n```",text,re.DOTALL|re.IGNORECASE)
    if fence:
        text=fence.group(1)
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result:
                raise ValueError('Duplicate decision key '+key)
            result[key]=value
        return result
    return json.loads(text,object_pairs_hook=unique)


def decision_action(decision):
    if not isinstance(decision, dict):
        raise AgenticError('decision', 'Expected a JSON decision object')
    action = decision.get('action', decision.get('type'))
    if not isinstance(action, str):
        raise AgenticError('decision', 'Expected a string decision action')
    action = action.upper()
    tag = decision.get('type')
    decisions = {'SYSTEM_CALL', 'POLICY_SUBMIT', 'POLICY_REVISE', 'WAIT', 'ASK_USER', 'COMPLETE', 'ABORT'}
    if isinstance(tag, str) and tag.upper() in decisions and tag.upper() != action:
        raise AgenticError('decision', 'Conflicting decision action and type')
    return action


def retry_policy(plan,target):
    """Compile only the checked replacement pickup. Continue the remaining goal by revision."""
    lines=['async def main(sdk, apps):']
    def move(key):
        fields=plan[key]
        args=', '.join(f'{k}={fields[k]!r}' for k in ('position_m','orientation_xyzw','speed_scale'))
        lines.append(f'    {key} = await sdk.robot.move_tip({args})')
        if key!='inspection':
            lines.extend([f'    if not {key}["target_reached"]:',f'        return {key}'])
    if plan.get('approach_via'):move('approach_via')
    move('approach')
    move('contact')
    lines.extend(['    before = await sdk.robot.snapshot()',
                  f'    closed = await sdk.robot.set_gripper(opening=0.0, settle_steps={plan["close_steps"]!r})',
                  '    if not closed["command_completed"]:', '        return closed',
                  '    after = await sdk.robot.snapshot()'])
    move('inspection')
    verify=f'return await sdk.evidence.verify(effect="payload_held", object_id={target!r})'
    lines.extend(['    if not inspection["target_reached"]:', '        '+verify, '    '+verify])
    return '\n'.join(lines)+'\n'


def recovery_outcome(row,milestone):
    """Only receipt-backed transitions count, never the text of a new decision."""
    book=row['grasp_recovery']
    recent=row.setdefault('decision_outcomes',[])
    fresh=milestone and milestone not in book['seen']
    if fresh:book['seen'].append(milestone)
    book['stalls']=0 if fresh else book['stalls']+1
    recent.append('recovery:'+(milestone or 'stalled'))
    del recent[:-12]


def execution_outcome(row,world,operations):
    """Follow the unresolved physical blocker across turns, not a hash of the policy text."""
    from agentic.kernel.services.physical_evidence import recovery_book,RECOVERY_LIMITS,semantic_category
    if not world or not getattr(world,'episode',None):return
    book=recovery_book(row,world.episode)
    if book.get('active'):return  # bounded grip recovery owns this decision
    blocked=book.pop('refresh_block',None)
    if blocked and blocked['code'] in ('execution_no_progress','perception_blocked'):return blocked
    pending=book.get('execution_block')
    # Keep location milestones separate from transport/recovery failures. A new
    # alias spelling, operation ID or graph revision does not create an object.
    locating=pending if pending and pending['capability']=='perception.locate' else None
    if locating:pending=None
    fresh_geometry=False
    unknown=book.setdefault('unknown_locations',{})
    seen=book.setdefault('located',[])
    attempted=None
    def milestone(kind,target):
        ids=book.setdefault(kind,[])
        if target in ids:return False
        ids.append(target)
        return True

    def location_key(o):
        params=o.get('params') or {}
        region=params.get('target') or {}
        if params.get('object_id'):return world.canonical(params['object_id'])
        alias=region.get('name','').strip().casefold()
        known=book.get('instance_aliases',{}).get(alias)
        return world.canonical(known) if known else json.dumps(
            [semantic_category(alias),region.get('pixel'),region.get('bounds')])
    frame=world.robot
    pose=[round(x,3) for x in frame.get('tcp_position_m',[])]
    rotation=[round(x,3) for x in frame.get('tcp_orientation_xyzw',[])]
    physical=dict(tcp=pose,rotation=rotation,opening=frame.get('gripper_opening'))
    def target_of(o,v):
        params=o.get('params') or {}
        target=params.get('object_id') or v.get('object_id')
        if target:return world.canonical(target)
        if params.get('instance_id'):
            target=world.resolve_id(params['instance_id'])
            if target:return target
        if o['capability']=='perception.locate':
            return (params.get('target') or {}).get('name')
        grip=world._grip_fence.get(row['acb_id'])
        held=world.retention(row['acb_id'],grip) if grip else None
        if held:return held['subject']
        return None

    for o in operations:
        cap=o['capability']
        if cap=='world.read':
            # Reading the same state twice cannot keep a failed lookup alive.
            snapshot=o.get('result') or {}
            for obj in snapshot.get('objects',[]) or [snapshot.get('object') or {}]:
                if (obj.get('visible') and obj.get('status')=='observed' and obj.get('position_m')
                        and obj.get('artifact_id')==frame.get('artifact_id') and obj.get('object_id')
                        and not any(world.canonical(obj['object_id'])==t for t,_ in seen)):
                    new_observation=milestone('observed_objects',world.canonical(obj['object_id']))
                    if locating and new_observation and (obj['object_id']==locating['target'] or
                            obj.get('category')==locating.get('category')):fresh_geometry=True
        if cap not in ('robot.move_tip','robot.set_gripper','grasp.plan','placement.plan',
                       'perception.locate','evidence.verify','evidence.bind_targets'):continue
        v=o.get('result') if isinstance(o.get('result'),dict) else {}
        err=o.get('error') or {}
        target=target_of(o,v)
        if err.get('code')=='perception_blocked':
            return dict(code='perception_blocked',capability=cap,target=target,
                        reason=err['message'],physical=physical,operation=o['id'])
        if o['state']=='succeeded' and v.get('command_completed') and not v.get('reused'):
            if (v.get('target_reached') or (cap=='robot.set_gripper' and v.get('target_opening')==0)
                    or (cap=='robot.move_tip' and v.get('plate_retreat_of'))):
                fresh_geometry=True
                if pending and (physical!=pending['physical'] or cap==pending['capability']):
                    pending=None
                continue
        if cap=='perception.locate' and not (o.get('params') or {}).get('confirm_stationary'):
            key=location_key(o)
            if (o['state']=='succeeded' and v.get('status')=='PASS' and target and
                    v.get('observation_id')==frame.get('artifact_id') and v.get('center_m')):
                center=v['center_m']
                prior=next((p for t,p in seen if t==target),None)
                duplicate=any(math.dist(center,p)<.005 for _,p in seen)
                if prior is None and (v.get('track_id') is not None or not duplicate):
                    seen.append([target,center])
                    fresh_geometry=True
                previous=unknown.pop(key,None)
                if prior is not None and previous is not None and frame.get('step',-1)>previous:
                    fresh_geometry=True
                if v.get('planner_alias') and v.get('world_state_hit'):
                    fresh_geometry |= milestone('bound_objects',target)
                key=target
            else:
                unknown[key]=frame.get('step',-1)
            region=(o.get('params') or {}).get('target') or {}
            if not attempted or v.get('status')!='PASS':
                attempted=dict(goal=row['original_goal'],capability=cap,target=key,physical=physical,
                               category=semantic_category(region.get('name','')),
                               reason=err.get('code') or v.get('reason') or 'repeated_location',turns=0)
            continue
        if (cap=='placement.plan' and pending and pending['capability']=='robot.move_tip'
                and pending['reason']=='target_not_reached' and target==pending['target']
                and (o.get('params') or {}).get('before')==frame.get('artifact_id')
                and v.get('reason') in ('outside_release_area','no_confirmed_payload_surface')
                and not v.get('operation_plan')):
            grip=world._grip_fence.get(row['acb_id'])
            relation=world.retention(row['acb_id'],grip) if grip else None
            if relation and world.missed_plate_transport(relation,world.kernel.acbs.agent.history(row['acb_id'])):
                return dict(code='no_checked_remaining_route',reason=v['reason'],physical=physical,
                            grip_operation_id=grip,operation=o['id'],plate_check=v.get('plate_check'))
        if (cap=='grasp.plan' and target and v.get('status')=='PASS' and v.get('operation_plan')
                and (o.get('owner') or {}).get('source')=='dag_node'):
            fresh_geometry |= milestone('executable_objects',target)
        if v.get('status')=='PASS' or (cap=='evidence.bind_targets' and v.get('bindings')):
            region=(o.get('params') or {}).get('target')
            name=region.get('name') if isinstance(region,dict) else None
            if pending and (not pending['target'] or target==pending['target'] or
                            (cap=='perception.locate' and name==pending['target'])) and (
                    cap==pending['capability'] or
                    (cap=='placement.plan' and pending['capability']=='robot.move_tip' and
                     (v.get('operation_plan') or (v.get('reason')=='plate_open'
                      and (v.get('plate_check') or {}).get('area_ok'))))):
                pending=None
            continue
        if pending:continue
        if cap=='evidence.verify' and v.get('effect')=='payload_held' and v.get('status')=='UNKNOWN':
            continue  # Inconclusive retention alone is not an execution failure.
        if (not err and v.get('status') not in ('UNKNOWN','FAIL') and v.get('target_reached') is not False):
            continue
        reason=err.get('code') or v.get('reason') or 'target_not_reached'
        params=o.get('params') or {}
        pending=dict(goal=row['original_goal'],capability=cap,target=target,physical=physical,
                     destination=params.get('destination_object_id'),effect=params.get('effect'),reason=reason,turns=0)

    if blocked and not pending:
        pending=dict(goal=row['original_goal'],capability=blocked['capability'],target=None,
                     physical=physical,reason=blocked['code'],turns=0)
    if not pending and not fresh_geometry and (attempted or locating):
        # A different unresolved pixel or spelling cannot buy an extra turn.
        # A turn with any real independent milestone did not enter this branch.
        pending=locating or attempted
    if not pending:
        book.pop('execution_block',None)
        return
    pending['turns']+=1
    book['execution_block']=pending
    import hashlib
    key={k:v for k,v in pending.items() if k!='turns'}
    signature=hashlib.sha256(json.dumps(key,sort_keys=True).encode()).hexdigest()
    recent=row.setdefault('decision_outcomes',[])
    recent.append('blocked:'+signature)
    del recent[:-12]
    if pending['turns']>=RECOVERY_LIMITS['stalls']:
        return dict(code='execution_no_progress',**pending)


def tabletop_match(initial, live, tolerance):
    """A repeat pick needs the same unobstructed body on its original support."""
    if not initial or not live or initial['name']!=live['name']:return False
    from agentic.kernel.services.physical_evidence import RECOVERY_LIMITS
    # An end can be hidden while the observed thickness and support remain
    # unchanged. This only schedules a fresh checked plan, never a closure.
    length,width,height=initial['extent_m']
    a,b,c=live['extent_m']
    return (abs(initial['center_m'][2]-live['center_m'][2])<=2*tolerance
            and abs(b-width)<=2*tolerance and abs(c-height)<=2*tolerance
            and length*RECOVERY_LIMITS['visibility']<=a<=length+2*tolerance)


def transfer_evidence(target,views,robot,reason):
    """Record only relevant geometry. A new image ID alone cannot unlock a failed goal."""
    item=views.get(target)
    nearby={}
    if item:
        for oid,other in views.items():
            if not other or oid==target:continue
            if math.dist(item['center_m'],other['center_m'])<=sum(
                    math.hypot(*x['extent_m'][:2]) for x in (item,other)):
                nearby[oid]=other['center_m']
    return dict(center=item['center_m'] if item else None,extent=item['extent_m'] if item else None,
                nearby=nearby,step=robot['step'],tcp=robot['tcp_position_m'],reason=reason)


def revisit_reason(old,new,tolerance):
    if new['step']<=old['step'] or not new['center']:return
    if not old['center']:return 'observation_restored'
    if math.dist(old['extent'],new['extent'])>2*tolerance:return 'geometry_restored'
    if math.dist(old['center'],new['center'])>2*tolerance:return 'target_moved'
    if any(k in new['nearby'] and math.dist(v,new['nearby'][k])>2*tolerance
           for k,v in old['nearby'].items()):return 'nearby_change'
    if old['reason'] in ('approach','contact','via','pose_precondition','execution_no_progress',
                         'no_feasible_observed_transfer','skipped','missing_current_measurement'):
        if math.dist(old['tcp'],new['tcp'])>2*tolerance:return 'new_approach_start'


def revisit_transfer(book,sid,views,plate,robot):
    """Only independent, empty-handed work. Never clear the grip or attempt ledger."""
    from agentic.kernel.services.physical_evidence import recovery_limit
    old=book.get('deferred',{}).get(sid)
    if (not old or not plate or book.get('active') or sid in book['completed']
            or sid in book.get('return_visits',{}) or recovery_limit(book,sid)
            or book['blocked'].get(sid) not in (None,'no_legal_candidate')):return
    initial=book['initial_views'].get(sid)
    current=views.get(sid)
    tol=book['pose_resolution']
    if not tabletop_match(initial,current,tol):return
    # Even if the plate is partially occluded, do not pick a placed neighbour.
    if not any(abs(current['center_m'][i]-plate['center_m'][i])>
               plate['extent_m'][i]/2+tol for i in (0,1)):return
    if book['attempts'].get(sid) and old['reason'] not in ('plate_outside','untouched_slot') and (
            book['blocked'].get(sid)!='no_legal_candidate'):return
    return revisit_reason(old,transfer_evidence(sid,views,robot,''),tol)


class PlanningAgent:
    def __init__(self,manager):
        self.manager=manager
        self.store=manager.store
        self.kernel=manager.kernel

    def owner(self,row,origin='agent',node=None,call=None,causes=()):
        return dict(acb_id=row['acb_id'],session_id=row['conversation_id'],source=origin,origin=origin,
                    episode_id=getattr(getattr(self.kernel,'world',None),'episode',None),
                    goal_generation=row.get('goal_generation',0),agent_epoch=row['agent_epoch'],attempt_id=row['attempt_id'],agent_turn_id=row['agent_turn'],
                    policy_revision=row['policy_revision'] or None,graph_revision=row['graph_revision'] or None,
                    node_id=node,call_id=call,causal_operation_ids=list(causes))

    def history(self,key):
        with self.store.connection() as db:
            return [json.loads(r[0]) for r in db.execute('SELECT body FROM native_operations WHERE acb=? ORDER BY rowid',(key,))]

    async def wait_op(self,key,op_id):
        scheduler=self.kernel.scheduler
        try:
            await scheduler.events[op_id].wait()
        except asyncio.CancelledError:
            if verifying_evidence():
                # The verifier owns this child. Drain it before releasing the parent.
                job=scheduler.jobs[op_id]
                child=scheduler.operations[op_id]
                if not job.done() and child.cancel_requested_at is None and not scheduler.cancel_pending(op_id):
                    child.cancel_requested_at=time.time()
                    job.cancel()
                await asyncio.gather(job,return_exceptions=True)
            raise
        op=scheduler.get(key,op_id)
        if op['state']!='succeeded':
            raise AgenticError(**(op['error'] or {'code':op['state'],'message':'Operation interrupted'}))
        return op['result']

    async def infer(self,row,messages,owner,*,structured=True,max_tokens=None):
        key=row['acb_id']
        ident=self.kernel.models.start(messages,row['conversation_id'],False,structured,'planning',owner=owner,max_tokens=max_tokens)['id']
        graph=self.kernel.graphs.get(key)
        if graph and owner.get('node_id') and owner['call_id']==owner['node_id']:
            graph.operations[owner['node_id']]=ident
        return await self.wait_op(key,ident)

    async def _fresh_pick(self,row,owner,params):
        """Refresh only the selected grasp. All replacement calls use the current ACB lease."""
        world=self.kernel.world
        key=row['acb_id']
        active=self.kernel.effects.grip_operation(key,'ladder')
        scope=(key,owner['agent_epoch'],owner.get('graph_revision'))
        remap=world._replacements.get(scope)
        if remap:
            old,new,ident=remap
            for phase in ('approach_via','approach','contact','inspection','clearance','transit','release','retreat'):
                if phase in old and all(params.get(k)==old[phase].get(k) for k in ('position_m','orientation_xyzw')):
                    if phase not in new:raise AgenticError('pose_precondition','Replacement lacks this waypoint')
                    if active and world.bindings.get(active,{}).get('plan_operation')!=ident:
                        raise AgenticError('pose_precondition','Replacement belongs to another grip')
                    params=dict(new[phase])
                    break
        if active:return owner,params
        chosen=world.selected_waypoint(key,params)
        if not chosen:return owner,params
        ident,route,stage=chosen
        old_route=remap[0] if remap and remap[2]==ident else route
        world.refresh()
        start_frame=world.robot['artifact_id']
        if start_frame==route['observation_id']:
            return dict(owner,sws_exposure=start_frame),params
        from agentic.kernel.services.physical_evidence import recovery_book,RECOVERY_LIMITS,recovery_remaining
        target=world.canonical(route['object_id'])
        limit=float(self.kernel.config.kernel.get('perception_wait_s',40.))
        book=row.get('grasp_recovery') or {}
        if book.get('active'):limit=min(limit,recovery_remaining(book))
        def left():
            if time.time()>=deadline:raise AgenticError('perception_blocked','Candidate refresh timed out')
            return deadline-time.time()
        def note(kind,**data):
            with self.store.transaction() as db:
                self.store.event(db,key,'sws.'+kind,dict(target=target,plan=ident,stage=stage,
                    step=world.latest_device_step,frame=world.robot['artifact_id'],**data))
        async def child(name,args,*,motion=False):
            left()
            child_owner=dict(owner,call_id='sws-'+name,causal_operation_ids=[ident])
            if motion:child_owner.update(sws_exposure=world.robot['artifact_id'])
            op=self.kernel.scheduler.submit(key,name,args,owner=child_owner,source_node=owner['node_id'],
                                            timeout=None if motion else left())
            # Do not cancel an already dispatched motion to enforce a perception deadline.
            return op,await self.wait_op(key,op)

        while True:
            # A replacement approach advances the device. Its new exposure has
            # its own perception wait, still inside the ACB and retry limits.
            deadline=min(row['deadline'],time.time()+limit)
            frame=await asyncio.wait_for(world.require_current(row,'grasp.contact'),left())
            if not frame:raise AgenticError('perception_blocked','Missing registered scene')
            fid=frame['artifact_id']
            if not world._owns_frame(key,fid):
                _,photo=await child('robot.snapshot',{})
                if photo.get('artifact_id')!=fid:raise AgenticError('stale_observation','Device advanced')
            info=world.measurement(target)
            if not info:
                _,located=await child('perception.locate',dict(before=fid,object_id=route['object_id']))
                if located.get('status')=='PASS':info=world.measurement(target)
            if not info:raise AgenticError('missing_current_measurement','Cannot confirm current target geometry')
            check=await asyncio.wait_for(world.check_pickup(key,ident,route,stage,frame,info),left())
            note('candidate_checked',candidate=route['candidate_id'],measurement=info['instance_id'],check=check)
            if check['status']=='PASS':return dict(owner,sws_exposure=fid),params
            initial=book.get('initial_views',{}).get(target)
            if initial and not tabletop_match(initial,info,book['pose_resolution']):
                note('pickup_occluded',extent=info['extent_m'],reference=initial['extent_m'])
                raise AgenticError('missing_current_measurement','Cannot resample from a distorted pickup surface')
            if book.get('active'):
                raise AgenticError('pose_precondition','Failed-grip recovery requires its original feedback binding')
            # The destination or a neighbour can drift under the fingers.
            # Try checked alternatives of this exact plan from actual approach
            # before sampling again. Never reuse stale target geometry.
            if stage=='contact' and check['status']=='UNKNOWN' and not check.get('changed'):
                plan=next((o['result'] for o in self.history(key) if o['id']==ident),{})
                for alt in plan.get('alternatives',[]):
                    if (alt.get('candidate_id')==route['candidate_id'] or
                            alt.get('trajectory_check')!='sampled_urdf_depth' or
                            alt.get('destination_id')!=route.get('destination_id') or
                            alt.get('object_id')!=route['object_id'] or
                            alt.get('close_steps')!=route.get('close_steps')):continue
                    trial=await asyncio.wait_for(world.check_pickup(key,ident,alt,stage,frame,info),left())
                    note('candidate_checked',candidate=alt['candidate_id'],measurement=info['instance_id'],check=trial)
                    if trial['status']!='PASS':continue
                    world._replacements[scope]=(old_route,alt,ident)
                    note('candidate_replaced',new_plan=ident,new_candidate=alt['candidate_id'])
                    return dict(owner,sws_exposure=fid),dict(alt[stage])
            with self.store.edit(key,lease=(owner['attempt_id'],owner['agent_epoch'])) as (db,parent):
                ledger=recovery_book(parent,world.episode)
                attempts=len(ledger['attempts'].get(target,[]))
                phase=ledger.get('return_visits',{}).get(target)
                suffix=':revisit' if phase and phase['attempts']==attempts else ''
                seen=ledger.setdefault('refreshes',{}).setdefault(target+':'+str(attempts)+suffix,[])
                if fid in seen or len(seen)>=RECOVERY_LIMITS['stalls']:
                    raise AgenticError('execution_no_progress','No fresh checked grasp after bounded refresh')
                seen.append(fid)
            dest=route['destination_id']
            if not world.measurement(dest):
                await child('perception.locate',dict(before=fid,object_id=dest))
            with self.store.connection() as db:
                raw=db.execute('SELECT body FROM native_inputs WHERE id=?',(ident,)).fetchone()
            original=json.loads(raw[0]) if raw else {}
            options={k:original[k] for k in ('release_strategy','top_k','backend','section','exclude_sections',
                                              'later_goals','retry_release','next_instance_id') if k in original}
            # Planning has a separate registered timeout. Do not bill it to SWS.
            from agentic.sdk.spatial import CONTRACTS
            deadline=min(row['deadline'],time.time()+CONTRACTS['grasp.plan'].timeout_s)
            replacement,reply=await child('grasp.plan',dict(before=fid,object_id=target,destination_object_id=dest,**options))
            updated=reply.get('operation_plan')
            if (reply.get('status')!='PASS' or not updated or replacement not in world.bindings or
                    updated['trajectory_check']!='sampled_urdf_depth' or
                    world.canonical(updated['object_id'])!=target or
                    world.canonical(updated['destination_id'])!=world.canonical(dest)):
                raise AgenticError('pose_precondition',reply.get('reason') or 'No checked replacement')
            note('candidate_replaced',new_plan=replacement,new_candidate=updated['candidate_id'])
            ident,route=replacement,updated
            world._replacements[scope]=(old_route,route,ident)
            if stage=='approach_via' and stage not in route:
                raise AgenticError('pose_precondition','Cannot substitute an absent via point')
            params=dict(route[stage])
            for phase in ('approach_via','approach'):
                if phase==stage:break
                if phase in route:
                    _,receipt=await child('robot.move_tip',route[phase],motion=True)
                    if not receipt.get('target_reached'):
                        raise AgenticError('pose_precondition','Updated approach was not reached')
            if world.robot['artifact_id']==fid:return dict(owner,sws_exposure=fid),params

    async def call(self,row,owner,name,params,timeout=None):
        key=row['acb_id']
        if name=='llm.chat':
            return await self.infer(row,params['messages'],owner,structured=False)
        world=getattr(self.kernel,'world',None)
        if world and world.episode:
            try:
                # A just-captured release frame can precede its stream instances.
                support=(name=='evidence.verify' and params.get('effect')=='supported_by'
                         and not world._ended and not params.get('observation_id')
                         and params.get('artifact_id',world.robot.get('artifact_id'))==world.robot.get('artifact_id'))
                if ((support or name in ('world.read','perception.locate','grasp.plan','placement.plan'))
                        and not params.get('at_artifact_id')
                        and params.get('before',world.robot.get('artifact_id'))==world.robot.get('artifact_id')):
                    await world.require_current(row,name)
                if world.categories and name=='robot.move_tip' and owner.get('source')!='local_retreat':
                    owner,params=await self._fresh_pick(row,owner,params)
            except (asyncio.TimeoutError,AgenticError,ValueError,KeyError) as exc:
                code=exc.code if isinstance(exc,AgenticError) else 'perception_blocked'
                with self.store.edit(key,lease=(owner['attempt_id'],owner['agent_epoch'])) as (db,parent):
                    from agentic.kernel.services.physical_evidence import recovery_book
                    book=recovery_book(parent,world.episode)
                    book['refresh_block']=dict(code=code,reason=str(exc) or 'refresh_timeout',capability=name)
                    self.store.event(db,key,'sws.candidate_blocked' if name=='robot.move_tip' else
                                     'sws.request_blocked',book['refresh_block'])
                raise AgenticError(code,str(exc) or 'Failed to refresh current grasp') from exc
        ident=self.kernel.scheduler.submit(key,name,params,owner=owner,source_node=owner['node_id'],timeout=timeout)
        graph=self.kernel.graphs.get(key)
        if graph and owner['node_id'] and owner['call_id']==owner['node_id']:
            graph.operations[owner['node_id']]=ident
        result=await self.wait_op(key,ident)
        if (world and name=='robot.set_gripper' and params.get('opening')==0
                and result.get('command_completed')):
            # Supply the actual selected route to the caller without changing
            # the device receipt. A refreshed plan can add or omit waypoints.
            replacement=world._replacements.get((key,owner['agent_epoch'],owner.get('graph_revision')))
            binding=world.bindings.get(ident)
            if (replacement and binding and binding['owner_acb']==key and
                    binding['plan_operation']==replacement[2] and
                    binding['candidate']==replacement[1]['candidate_id']):
                return dict(result,refreshed_plan=replacement[1])
        return result

    async def tools(self,row,calls):
        if not isinstance(calls,list) or not 1<=len(calls)<=16:
            raise AgenticError('decision','Expected one to sixteen calls')
        ids=[c['id'] for c in calls]
        if not all(isinstance(i,str) and 0<len(i)<=128 for i in ids) or len(set(ids))!=len(ids):
            raise AgenticError('decision','Tool call IDs must be distinct')
        async def run(c):
            owner=self.owner(row,call=c['id'])
            try:
                value=await self.call(row,owner,c['name'],c.get('params',{}))
                result={'result':value}
            except AgenticError as e:
                result={'error':e.to_dict()}
            ops=[op for op in self.history(row['acb_id']) if op['owner']==owner]
            return dict(call_id=c['id'],operation_ids=[op['id'] for op in ops],**result)
        records=await asyncio.gather(*(run(c) for c in calls))
        images=[r['result']['artifact_id'] for r in records if isinstance(r.get('result'),dict)
                and r['result'].get('image_available') and r['result'].get('artifact_id')]
        from .context import project
        return message(project(records),images)

    def checkpoint(self,key,lease,graph):
        if any(state in STOP for state in graph.states.values()):
            for ident in graph.operations.values():
                self.kernel.scheduler.cancel_pending(ident)
        with self.store.edit(key,lease=lease) as (db,row):
            row['execution_state']=graph.snapshot()

    async def execute(self,row,lease,decision):
        key=row['acb_id']
        state=row['execution_state'] or {}
        graph=self.kernel.submit_graph(key,decision['source'],self.owner(row),
                    base_graph_revision=row['graph_revision'],base_state_revision=state.get('state_revision',0),
                    invalid=decision.get('invalidate',()),preserve=decision.get('preserve',{}))
        return await self.drive(key,lease,graph)

    async def drive(self,key,lease,graph):
        row=self.store.read(key)
        async def dispatch(node,n,params):
            active=self.store.read(key).get('grasp_recovery',{}).get('active')
            if active and active['stage']!='retry':
                raise AgenticError('precondition_failed','Lift failed. Invalidate dependent operations.',
                                   dict(command_may_have_been_sent=False,grip_operation=active['grip']))
            causes=[graph.operations[d] for d in n['dependencies'] if d in graph.operations]
            owner=self.owner(row,'dag_node',node,node,causes)
            timeout=graph.cache.get(n.get('timeout_binding'))
            return await self.call(row,owner,n['capability_id'],params,timeout)
        checkpoint=lambda g:self.checkpoint(key,lease,g)
        result=await graph.run(dispatch,checkpoint)
        if getattr(self.kernel,'world',None) and self.kernel.world.terminal_event(key):
            return message(dict(event='episode_ended',graph_revision=graph.revision))
        active=self.store.read(key).get('grasp_recovery',{}).get('active')
        if active and active['stage']!='retry':
            return message(dict(event='grasp_failed',recovery_from=active['ref']))
        if graph.evidence_wait and not active and self.kernel.config.vision.get('evidence_recovery',True):
            for node,pending in list(graph.evidence_wait.items()):
                verifier=graph.nodes[node]
                params=dict(zip(verifier['names'],pending['inputs']))
                hint=pending['result'].get('supplement')
                if hint and hint!='acquire_current_frame':
                    continue
                current=self.store.read(key)
                if exhausted(current,'recoveries'):
                    break
                source=next((o for o in self.history(key)
                             if o['id']==pending['result'].get('source_operation_id')),None)
                if not source or not (source.get('result') or {}).get('image_available'):
                    continue
                # Repeat only an owned read-only camera operation. Preserve its original parameters.
                if source['kind'] not in ('query','artifact') or self.kernel.catalog.get(source['capability']).motion:
                    continue
                with self.store.edit(key,lease=lease) as (db,current):
                    charge(current,recoveries=1)
                    self.store.event(db,key,'evidence.refresh',dict(node_id=node,source=source['id'],graph_revision=graph.revision))
                    raw=db.execute('SELECT body FROM native_inputs WHERE id=?',(source['id'],)).fetchone()
                owner=self.owner(current,'dag_node',node,'refresh-'+node,[source['id'],graph.operations[node]])
                try:
                    image=await self.call(current,owner,source['capability'],json.loads(raw[0]) if raw else {})
                except AgenticError:
                    continue
                old_path=(self.kernel.config.root/'var/data/photos'/source['result']['artifact_id']/'frame.jpg')
                new_path=(self.kernel.config.root/'var/data/photos'/image['artifact_id']/'frame.jpg')
                if old_path.is_file() and new_path.is_file() and old_path.read_bytes()==new_path.read_bytes():
                    old_depth=old_path.with_name('rgbd.npz')
                    new_depth=new_path.with_name('rgbd.npz')
                    if not (old_depth.is_file() and new_depth.is_file()) or old_depth.read_bytes()==new_depth.read_bytes():
                        continue
                observed=next(o for o in reversed(self.history(key)) if o['owner']==owner)
                if 'artifact_id' in params:params['artifact_id']=image['artifact_id']
                if 'observation_id' in params:params['observation_id']=observed['id']
                graph.retry_evidence(node,[params[k] for k in verifier['names']])
            checkpoint(graph)
            result=await graph.run(dispatch,checkpoint)
        if graph.evidence_wait:
            with self.store.edit(key,lease=lease) as (db,current):
                current.update(status='RUNNING',agent_phase='PLANNING',
                               error={'code':'evidence_pending','nodes':list(graph.evidence_wait)})
                self.store.event(db,key,'evidence.suspended',dict(nodes=list(graph.evidence_wait),revision=graph.revision))
        history=self.history(key)
        ops=[op for op in history if op['owner'].get('graph_revision')==graph.revision]
        snapshot=graph.snapshot()
        payload=dict(result=result,graph_revision=graph.revision,operations=[
            {'id':o['id'],'capability':o['capability'],'state':o['state']} for o in ops])
        # A policy may have returned early on target_reached=False. Give a revision
        # the live grip and destination instead of pointing it back to the old plan.
        world=getattr(self.kernel,'world',None)
        if (world and not any(o['capability']=='placement.plan' for o in ops)
                and any(o['capability']=='robot.move_tip' and o['id']==world.robot.get('operation_id')
                        and (o.get('result') or {}).get('target_reached') is False for o in ops)):
            grip=world._grip_fence.get(key)
            relation=world.retention(key,grip) if grip else None
            if relation:
                missed=world.missed_plate_transport(relation,history)
                if missed:
                    payload['missed_plate_transport']=dict(missed,measured_tcp=world.robot['tcp_position_m'],
                        instruction='Keep this grip. Resume with snapshot and placement.plan from the measured TCP. Never replay the missed motion.')
        if graph.evidence_wait or any(s in STOP for s in graph.states.values()):
            payload['snapshot']=self.kernel.get_execution_snapshot(key)
            # The detailed public snapshot stays queryable in the ACB. Keep the model input bounded.
            payload['snapshot']['graph']={k:{'capability':n.get('capability_id'),'kind':n['kind'],
                                                 'inputs':n['inputs'],'guard':n['guard']}
                                          for k,n in graph.nodes.items() if n['kind']=='call'}
            payload['snapshot']['operation_history']=[{k:o[k] for k in ('id','capability','state','error')}
                                                       for o in payload['snapshot']['operation_history']]
            # The journal retains full results. For completed calls keep the facts that
            # can inform a revision plus a durable read reference for larger outputs.
            snap=payload['snapshot']
            snap['output_bindings']={k:dict(operation_id=graph.operations[k],
                 summary={f:v[f] for f in ('status','reason','failure_stage','supplement','reused_failure','target_reached','object_id','instance_id','observation_id','position_m','artifact_id') if isinstance(v,dict) and f in v})
                 for k,v in snap['output_bindings'].items() if k in graph.operations}
            snap['operation_history']=[o for o in snap['operation_history'] if o['state']!='succeeded']+snap['operation_history'][-12:]
            payload['resources']=self.kernel.scheduler.resources.quarantined
        from .context import project
        return message(project(payload),[o['result']['artifact_id'] for o in ops if isinstance(o.get('result'),dict)
                              and o['result'].get('image_available')][-2:])

    def complete(self,row,decision):
        history=self.history(row['acb_id'])
        refs=decision.get('evidence',[])
        if not isinstance(refs,list) or not refs:
            raise AgenticError('evidence','Completion requires observation Operation IDs')
        ops={op['id']:op for op in history}
        if any(i not in ops or ops[i]['state']!='succeeded' for i in refs):
            raise AgenticError('evidence','Evidence is missing or unsuccessful')
        effects=[o for o in history if o['kind']=='command' and o['started_at']]
        verified_goal=any(ops[i]['capability']=='evidence.verify' and ops[i]['result'].get('verified') is True
                          and ops[i]['result'].get('goal')==row['current_goal']
                          and not ops[i]['result'].get('effect') for i in refs)
        if effects:
            criteria=set(row['acceptance_criteria'] or [row['current_goal']])
            established=set()
            from .reconciliation import evidenced
            for i in refs:
                op=ops[i]
                value=op.get('result')
                if not op['capability'].startswith('app.') or not isinstance(value,dict) or not value.get('effect_verified'):
                    continue
                receipt=dict(app_id=op['capability'][4:],source_node=op['owner'].get('node_id'),result=value)
                children=[c for c in history if op['id'] in c['owner'].get('causal_operation_ids',[])]
                if evidenced({'operations':children},receipt):
                    established.add(value.get('criterion'))
            last=max(o['finished_at'] or time.time() for o in effects)
            valid=criteria<=established or any(ops[i]['capability']=='evidence.verify' and ops[i]['started_at']>=last
                      and ops[i]['result'].get('verified') is True
                      and ops[i]['result'].get('goal')==row['current_goal'] and not ops[i]['result'].get('effect') for i in refs)
        else:
            valid=verified_goal or any(ops[i]['kind'] in ('query','artifact') and ops[i]['capability'].split('.')[0]
                      not in ('skill','capability','evidence') for i in refs)
        if not valid:
            raise AgenticError('evidence','Evidence does not establish the requested effect')
        return refs

    async def validate_read_answer(self,row,refs):
        # The agent requested completion. Resolve its proposed read evidence against
        # the goal before allowing a telemetry receipt to close a physical task.
        ops={o['id']:o for o in self.history(row['acb_id'])}
        if any(ops[i]['capability']=='evidence.verify' and ops[i]['result'].get('verified') for i in refs) or any(o['kind']=='command' and o['started_at'] for o in ops.values()):
            return None
        facts=[dict(id=i,capability=ops[i]['capability'],result=ops[i]['result']) for i in refs]
        messages=[{'role':'system','content':'Validate a read-only answer. Is the entire user request solely for information contained in the supplied measured results? If it asks to change the world or cannot be answered completely, return {"sufficient":false}. Otherwise return {"sufficient":true,"readings":[{"id":"operation ID","path":["field"]}]}. Use only exact JSON paths. Empty path means the entire measurement.'},
                  message(dict(goal=row['current_goal'],constraints=row['goal_constraints'],measurements=facts))]
        owner=self.owner(row,call='read-proof',causes=refs)
        answer=await self.infer(row,messages,owner)
        proof=json.loads(answer['content'])
        if proof.get('sufficient') is not True or not isinstance(proof.get('readings'),list) or not proof['readings']:
            raise AgenticError('evidence','Measurements do not establish this goal')
        result=[]
        for binding in proof['readings']:
            ident=binding['id']
            if ident not in refs or not isinstance(binding.get('path'),list):
                raise AgenticError('evidence','Unbound read result')
            value=ops[ident]['result']
            for part in binding['path']:
                if type(part) not in (str,int):raise AgenticError('evidence','Invalid measurement path')
                value=value[part]
            result.append(dict(operation_id=ident,path=binding['path'],value=value))
        return result

    def terminal_evidence(self,row):
        history=self.history(row['acb_id'])
        refs=[op['id'] for op in history if op['state']=='succeeded' and isinstance(op.get('result'),dict)
              and op['capability']=='evidence.verify' and op['result'].get('verified')
              and op['result'].get('goal')==row['current_goal'] and not op['result'].get('effect')]
        if not refs:return []
        try:return self.complete(row,{'evidence':[refs[-1]]})
        except AgenticError:return []

    async def finish_episode(self,key,lease,event):
        """One read-only goal assessment. No policy repair or reconnect after EpisodeOver."""
        row=self.store.read(key)
        history=self.history(key)
        last=next((o for o in reversed(history) if o['kind']=='command' and o.get('started_at')),None)
        if not last or last['id']!=event['operation_id']:
            raise AgenticError('terminal_ownership','Terminal event does not match the last dispatched command')
        refs=self.terminal_evidence(row)
        verdict='PASS' if refs else 'UNKNOWN'
        reason='terminal_camera_unavailable'
        evidence=[]
        if not refs:
            try:
                owner=self.owner(row,call='terminal-camera',causes=[last['id']])
                frame=await self.call(row,owner,'evidence.terminal_frame',{'view':'sequence'})
                reason=frame.get('reason',reason)
                if frame.get('terminal') and frame.get('source_operation_id')==last['id']:
                    result=await self.call(row,self.owner(row,call='terminal-goal',causes=[last['id']]),
                        'evidence.verify',dict(artifact_id=frame['artifact_id']))
                    verdict,reason=result['status'],result['reason']
                    evidence=result.get('source_operation_ids',[])
                    refs=self.terminal_evidence(row)
            except AgenticError as error:
                reason=error.code
        with self.store.edit(key,lease=lease) as (db,current):
            if current.get('goal_generation',0)!=row.get('goal_generation',0) or current['desired']!='RUNNING':return
            self.store.event(db,key,'episode.terminated',dict(operation=last['id'],verdict=verdict,refs=refs or evidence,
                             last_observation_step=self.kernel.world.latest_device_step))
            if refs:
                current.update(status='SUCCEEDED',agent_phase='ARCHIVED',error=None,evidence_refs=refs,
                               verified_progress={**current['verified_progress'],current['current_goal']:refs})
                self.store.event(db,key,'acb.completed',{'evidence':refs})
            else:
                current.update(status='FAILED',agent_phase='ARCHIVED',error=dict(
                    code='terminal_goal_failed' if verdict=='FAIL' else 'terminal_goal_uncertain',
                    message=reason,operation_id=last['id']))

    async def _local_reset(self,row,lease,active,failure):
        from agentic.kernel.services.physical_evidence import RECOVERY_LIMITS as limits,cpu_geometry,recovery_remaining
        from agentic.sdk.contracts import CONTRACTS
        key=row['acb_id']
        world=self.kernel.world
        gid=active['grip']
        ref=active['ref']
        history=self.history(key)
        for op in history:
            if op['kind']!='command':continue
            if not op.get('finished_at'):
                await self.wait_op(key,op['id'])
            elif (op.get('started_at') and op['state']!='succeeded'
                    and ((op.get('error') or {}).get('details') or {}).get('command_may_have_been_sent',True)):
                raise AgenticError('unsafe_reset','Uncertain command outcome')
        plan=next(o['result'] for o in history if o['id']==failure['plan'])
        route=next(p for p in [plan.get('operation_plan'),*plan.get('alternatives',[])]
                   if p and p['candidate_id']==failure['candidate'])
        _,source=world.resource(world.bindings[gid]['handle'],key)
        def time_left():
            remaining=min(row['deadline']-time.time(),recovery_remaining(row['grasp_recovery']))
            if remaining<=0:raise AgenticError('recovery_time_exhausted','Local recovery deadline')
            return remaining
        async def observe():
            world.refresh()
            while world.latest_perception_step<world.latest_device_step and not world.error and not world.closing:
                await asyncio.sleep(min(.05,time_left()))
                world.refresh()
            if world.error or world.closing or world.terminal_event(key):
                raise AgenticError('unsafe_reset','No live measured scene')
        for index in range(limits['retreats']+2):
            await observe()
            f=world.robot
            time_left()
            if (world._grip_fence.get(key)!=gid or failure['release_blocked']
                    or not world.empty_for_reset(key,gid) or world.episode!=failure['episode']):
                raise AgenticError('unsafe_reset','Cannot rule out another payload or superseded grip')
            params=dict(operation='local_retreat',frame=f,source=source,current=world.measurement(active['target']),
                urdf=self.kernel.config.vision['kinematics_urdf'],approach=route['approach'],
                contact=failure['contact']['position_m'],direction=failure['contact']['approach_direction'],
                resolution=self.kernel.catalog.get('robot.move_tip').metadata['physical_contract']['position_resolution_m'],
                visibility=limits['visibility'],distances_m=limits['distances_m'],visited=active['visited'],
                fallback=index==limits['retreats'])
            check=await asyncio.wait_for(cpu_geometry(self.kernel.config.vision['geometry_python'],
                world.root/'var/data/photos',params),time_left())
            with self.store.edit(key,lease=lease) as (db,current):
                self.store.event(db,key,'recovery.local_check',dict(grip=gid,index=index,frame=f,decision=check))
            move=check.get('selected')
            ready=check.get('ready')
            if not ready and (not move or index>limits['retreats']):
                raise AgenticError('unsafe_reset',check.get('reason','No safe local retreat or view'))
            if ready:
                name='robot.set_gripper'
                args=dict(opening=1.,settle_steps=route['open_steps'])
            else:
                name='robot.move_tip'
                args=move['pose']
                active['visited'].append(f['tcp_position_m'])
            time_left()
            checked=CONTRACTS[name].inputs(args)
            owner=dict(self.owner(row,'local_retreat',call=f'reset-{index}',causes=[gid]),
                reset_ref=ref,checked_frame=f['artifact_id'],checked_params=checked)
            receipt=await self.call(row,owner,name,checked)
            if not receipt.get('target_reached') or not receipt.get('command_completed'):
                raise AgenticError('unsafe_reset','Unconfirmed local reset command')
            if ready:break
        await observe()
        photo=await self.call(row,self.owner(row,'local_retreat',call='remeasure'),'robot.snapshot',{})
        post=world.robot
        opened=next((op for op in reversed(self.history(key)) if op['kind']=='command'),None)
        if (not opened or opened['owner']!=owner or opened['id']!=post.get('operation_id')
                or not photo.get('image_available') or photo['artifact_id']!=post.get('artifact_id')
                or world.episode!=failure['episode'] or post['step']<=f['step']
                or post['artifact_id']==f['artifact_id'] or not .95<=post.get('gripper_opening',0)<=1.
                or world.latest_perception_step!=post['step'] or self.kernel.effects.grip_operation(key,'ladder')):
            raise AgenticError('unsafe_reset','Missing post-reset observation')
        active['checked_frame']=f['artifact_id']
        return photo['artifact_id']

    def _end_recovery(self,key,lease,ref,reason,**details):
        from agentic.kernel.services.physical_evidence import recovery_remaining
        world=self.kernel.world
        with self.store.edit(key,lease=lease) as (db,row):
            book=row['grasp_recovery']
            a=book['active']
            if not a or a['ref']!=ref:return  # A different grip already failed.
            target=a['target']
            if recovery_remaining(book)<=0:reason='recovery_time_exhausted'
            book['elapsed']+=max(0.,time.time()-a['since'])
            book['active']=None
            f=book['failures'][a['grip']]
            f['outcome']=reason or 'retry_verified'
            event=dict(failure=ref,target=target,reason=reason,retry_grip=a.get('retry_grip'),
                plan=a.get('plan'),calls=book['calls'],elapsed=book['elapsed'],**details)
            self.store.event(db,key,'recovery.ended',event)
            if reason:
                book['blocked'][target]=reason
                # Only resume known independent transfers after a confirmed empty reset.
                alternatives=[]
                if a.get('frame') and not a.get('retry_grip') and reason in (
                        'grasp_attempts_exhausted','target_recovery_models_exhausted',
                        'no_legal_candidate','recovery_no_progress') and not self.kernel.effects.grip_operation(key,'ladder'):
                    alternatives=[oid for oid in book.get('destinations',{}) if oid not in book['blocked']
                        and oid not in book['completed'] and book['destinations'][oid]==f['destination']
                        and world.measurement(oid)]
                if not alternatives:
                    row.update(status='FAILED',agent_phase='ARCHIVED',error={'code':reason,'details':event})
                    return
                book['resume_check']=dict(attempts=sum(map(len,book['attempts'].values())),
                    completed=list(book['completed']))
                book['stalls']=0
                event.update(remaining_independent_targets=alternatives,
                             instruction='Skip the exhausted target. Continue only independent unfinished goals.')
            else:
                event['instruction']=('Pickup retried and checked. Resume this grip from the measured pose. '
                    'Read the replacement plan by operation.read. Do not repeat pickup. Preserve completed placements.')
            row.update(status='RUNNING',agent_phase='PLANNING',error=None)
            row['agent_context'].append(message(dict(recovery=event,completed=book['completed'])))

    async def _recover(self,row,lease):
        from agentic.kernel.services.physical_evidence import recovery_limit,same_contact
        key=row['acb_id']
        book=row['grasp_recovery']
        a=book['active']
        live=self.store.read(key)['grasp_recovery'].get('active')
        if not a or not live or (a['ref'],a['stage'],a['target'])!=(live['ref'],live['stage'],live['target']):return
        ref,target=a['ref'],a['target']
        f=book['failures'][a['grip']]
        def stop(reason,**detail):
            self._end_recovery(key,lease,ref,reason,**detail)
        try:
            if a['stage']=='reset':
                with self.store.edit(key,lease=lease) as (db,current):
                    live=current['grasp_recovery']
                    if live['active']['ref']!=ref or live['active']['stage']!='reset':return
                    live['active']['stage']='resetting'
                    live['failures'][a['grip']]['claimed']=True
                    current.update(agent_phase='RECOVERING',status='RUNNING')
                    charge(current,recoveries=1)
                    self.store.event(db,key,'recovery.claimed',dict(grip=a['grip'],ref=ref))
                frame=await self._local_reset(row,lease,a,f)
                with self.store.edit(key,lease=lease) as (db,current):
                    live=current['grasp_recovery']
                    if not live['active'] or live['active']['ref']!=ref or live['active']['stage']!='resetting':return
                    live['active'].update(stage='plan',frame=frame,visited=a['visited'])
                    live['failures'][a['grip']].update(reset_frame=frame,checked_frame=a.get('checked_frame'),
                                                       reset_revision=row['graph_revision'])
                    recovery_outcome(current,'reset:'+a['grip'])
                    self.store.event(db,key,'recovery.reset',dict(ref=ref,frame=frame))
                return
            if a['stage']=='plan':
                limit=recovery_limit(book,target)
                if limit:return stop(limit)
                if not f['destination']:return stop('no_legal_candidate',detail='unresolved_destination')
                owner=self.owner(row,'local_retreat',call='replacement-'+ref,causes=[a['grip']])
                result=await self.call(row,owner,'grasp.plan',dict(before=a['frame'],object_id=target,
                    destination_object_id=f['destination'],recovery_from=ref))
                op=next(o for o in reversed(self.history(key)) if o['owner']==owner)
                path=result.get('operation_plan') or {}
                if result.get('reason') in ('perception_pending','measurement_changed','tracking_not_ready'):
                    with self.store.edit(key,lease=lease) as (db,current):
                        recovery_outcome(current,None)
                        self.store.event(db,key,'recovery.stalled',dict(ref=ref,reason=result['reason']))
                    return
                if (result.get('status')!='PASS' or path.get('trajectory_check')!='sampled_urdf_depth'
                        or result.get('recovery_operation')!=ref or op['id'] not in self.kernel.world.bindings):
                    return stop('no_legal_candidate',detail=result.get('reason','unbound_or_unchecked_route'))
                choice=next(c for c in result['candidates'] if c['candidate_id']==path['candidate_id'])
                if any(same_contact(old['contact'],choice) for old in book['failures'].values()
                       if old.get('retry_target',old['target'])==target):
                    return stop('no_legal_candidate',detail='previously_failed_contact')
                with self.store.edit(key,lease=lease) as (db,current):
                    live=current['grasp_recovery']
                    live['active'].update(stage='retry',plan=op['id'])
                    recovery_outcome(current,'replacement:'+a['grip'])
                    self.store.event(db,key,'recovery.replacement',dict(ref=ref,plan=op['id'],old=f['contact'],
                        new={k:choice.get(k) for k in f['contact']},candidate=path['candidate_id']))
                return
            if a['stage']!='retry':return stop('unsafe_reset',detail='interrupted_reset_requires_reconciliation')
            if not a.get('retry_grip'):
                limit=recovery_limit(book,target)
                if limit:return stop(limit)
                plan=next(o['result'] for o in self.history(key) if o['id']==a['plan'])
                graph=self.kernel.graphs.get(key)
                invalid=[n for n,node in graph.nodes.items() if node['kind']=='call'] if graph else []
                await self.execute(row,lease,dict(source=retry_policy(plan['operation_plan'],target),invalidate=invalid))
            current=self.store.read(key)
            live=current['grasp_recovery']
            if not live['active'] or live['active']['ref']!=ref:return
            grip=live['active'].get('retry_grip')
            if grip:
                for op in reversed(self.history(key)):
                    value=op.get('result')
                    if (op['capability']=='evidence.verify' and op['state']=='succeeded' and value
                            and value.get('effect')=='payload_held' and not value.get('service_error')
                            and (value.get('active_references') or {}).get('grip_operation_id')==grip
                            and 'grip_context' in value and value['status'] in ('PASS','UNKNOWN')):
                        return stop(None,verification=op['id'],status=value['status'])
                return stop('retry_evidence_unavailable')
            return stop('retry_motion_failed')
        except (AgenticError,ValueError,KeyError,TypeError,StopIteration,asyncio.TimeoutError) as exc:
            reason=exc.code if isinstance(exc,AgenticError) else 'recovery_timeout' if isinstance(exc,asyncio.TimeoutError) else 'unsafe_reset'
            stop(reason,detail=str(exc) or type(exc).__name__)

    async def turn(self,key,lease):
        world=getattr(self.kernel,'world',None)
        event=world.terminal_event(key) if world else None
        if event:return await self.finish_episode(key,lease,event)
        row=self.store.read(key)
        book=row.get('grasp_recovery',{})
        if world and book.get('active') and book['episode']==world.episode:
            return await self._recover(row,lease)
        with self.store.edit(key,lease=lease) as (db,row):
            row.update(status='RUNNING',agent_phase='PLANNING',agent_turn=row['agent_turn']+1)
            if not row['agent_context']:
                guidance=(LADDER_POLICY if self.kernel.config.robot.get('backend')=='ladder'
                          else 'For registered Apps you may also use await apps.run(...) and cite verified receipts.')
                if getattr(self.kernel,'world',None):
                    guidance=guidance.replace('Plan each transfer from a fresh snapshot and its source and destination instance IDs.',
                        'Plan each transfer by persistent object_id and destination_object_id.').replace(
                        'with the post-lift snapshot, original before_artifact_id, source name as target and original instance_id.',
                        'using await sdk.evidence.verify(effect="payload_held", object_id=source_id).')
                    guidance+="""
Register task categories once after an initial snapshot with sdk.invoke("world.register",artifact_id=...,categories=...).
Read sdk.invoke("world.read",artifact_id=...) for current tracks. Use persistent object_id values directly.
Prefer sdk.grasp.plan(object_id=source_id,destination_object_id=dest_id) and
sdk.evidence.verify(effect="supported_by",object_id=source_id,destination_object_id=dest_id).
Camera and receipt references are resolved automatically. An instance ID identifies only one measurement.
Use perception.locate for ambiguous or missing measurements. If destination_support fails, supplement only
the destination via perception.locate(backend="grabcut",before=current_frame,target=...) using a tight
visible box and a seed on the support, excluding other objects. Use the returned ID only after checking identity.
Do not retry unchanged failures. For perception_pending read the updated state before planning.
Never issue more physical commands after episode_ended. The kernel will assess the final public view.
For a multi-object transfer to one destination, submit ONE Policy covering ALL resolved unfinished objects.
After world.read, use every required source's exact persistent object_id once. Keep the destination separate.
Do not request individual grasp plans in planning turns or read a single archived operation. Plan INSIDE the loop:
    done = []
    for source_id in ["<first real ID>", "<next real ID>"]:
        result = await sdk.grasp.plan(object_id=source_id, destination_object_id=dest_id)
        if result["status"] != "PASS":
            return {"done": done, "blocked": source_id, "reason": result.get("reason")}
        path = result["operation_plan"]
        # Write the entire guarded transfer here, using live results for this ID.
        # Only after verified placement:
        done.append(source_id)
    return {"done": done}
Replace placeholders with actual IDs. Never precompute later geometry. No return on success inside the loop.
On any blocker return verified IDs, current ID and stage. Never start another pickup with unresolved payload.
For a plate, the specific plate instructions above override generic release waypoints. Check approach and contact
before closing, use close_steps and open_steps, check command_completed on close, then verify after lift.
For place_on_support require reached transit and reached release before opening. Use opened["plate_retreat"] from the opening receipt for retreat.
Require target_reached on opening. After a checked plate retreat, also accept a completed
retreat with plate_retreat_of even if target_reached is false. Take a fresh snapshot and
require supported_by PASS before appending the ID. Plan the next pickup from the measured pose.
On revision skip verified objects and resume any active grip first. Recheck the whole goal before COMPLETE."""
                row['agent_context']=[{'role':'system','content':BOOTSTRAP+'\n'+guidance}]
            state=dict(original_goal=row['original_goal'],goal=row['current_goal'],constraints=row['goal_constraints'],
                       criteria=row['acceptance_criteria'],remaining={k:remaining(row,k) for k in row['budget']},
                       graph_revision=row['graph_revision'])
            calls_left=state['remaining']['model_calls']
            if calls_left is not None:
                state['model_allowance']={'remaining_total':calls_left,'planning_before_last_call':max(0,calls_left-1),
                                          'last_call_uses':['verification','recovery','policy submission']}
            if row['agent_turn']==1:
                state['registered_sdk']=self.kernel.discovery.abi
            from .context import prepare
            journal=self.history(key)
            messages,compaction=prepare(row['agent_context'],state,row,journal,self.kernel.config.client)
            if compaction:
                self.store.event(db,key,'context.compacted',compaction)
                row['agent_context']=messages[:-1]
        owner=self.owner(row,call='turn-'+str(row['agent_turn']))
        try:
            reply=await self.infer(row,messages,owner,max_tokens=compaction["reserved_output"] if compaction else None)
        except AgenticError as error:
            if compaction or not (error.details or {}).get('model_admission'):raise
            with self.store.edit(key,lease=lease) as (db,current):
                revised,compaction=prepare(current['agent_context'],state,current,journal,self.kernel.config.client,force=True)
                if compaction['after']['reservation_input']>=compaction['before']['reservation_input']:raise
                self.store.event(db,key,'context.compacted',compaction)
                current['agent_context']=revised[:-1]
            messages=revised
            reply=await self.infer(row,messages,owner,max_tokens=compaction["reserved_output"] if compaction else None)
        with self.store.edit(key,lease=lease) as (db,current):
            current['agent_context'].append(messages[-1])
            current['agent_context'].append({'role':'assistant','content':reply['content']})
        try:
            if reply.get('finish_reason') == 'length':
                raise AgenticError('model_output_limit','The provider exhausted its output limit before emitting a decision')
            decision=parse_decision(reply['content'])
            action=decision_action(decision)
            if action=='SYSTEM_CALL':
                feedback=await self.tools(row,decision['calls'])
            elif action in ('POLICY_SUBMIT','POLICY_REVISE'):
                feedback=await self.execute(row,lease,decision)
            elif action=='COMPLETE':
                refs=self.complete(row,decision)
                readings=await self.validate_read_answer(row,refs)
                with self.store.edit(key,lease=lease) as (db,current):
                    current.update(status='SUCCEEDED',agent_phase='ARCHIVED',error=None,evidence_refs=refs,
                                   verified_progress={**current['verified_progress'],current['current_goal']:refs},answer=readings if readings is not None else decision.get('answer'))
                    self.store.event(db,key,'acb.completed',{'evidence':refs})
                return
            elif action=='WAIT' and 'seconds' in decision:
                feedback=message(await self.call(row,self.owner(row,call='wait'),'system.sleep',{'seconds':decision['seconds']}))
            elif action in ('ASK_USER','WAIT','ABORT'):
                with self.store.edit(key,lease=lease) as (db,current):
                    if current.get('grasp_recovery',{}).get('execution_block'):
                        current.update(status='FAILED',agent_phase='ARCHIVED',error=dict(
                            code='execution_blocked',**current['grasp_recovery']['execution_block']))
                        return
                    if current.get('grasp_recovery',{}).get('failures'):
                        current.update(status='FAILED',agent_phase='ARCHIVED',
                            error={'code':'recovery_stopped','reason':decision.get('reason')})
                        return
                    current.update(status={'ABORT':'FAILED','WAIT':'WAITING_EVENT','ASK_USER':'WAITING_HUMAN'}[action],agent_phase=action,
                                   error={'code':action.lower(),'message':str(decision.get('reason',''))})
                return
            else:
                raise AgenticError('decision','Unrecognized decision')
        except (AgenticError,ValueError,KeyError,TypeError) as e:
            feedback=message({'error':e.to_dict() if isinstance(e,AgenticError) else str(e)})
        event=world.terminal_event(key) if world else None
        if event:return await self.finish_episode(key,lease,event)
        if self.store.read(key).get('grasp_recovery',{}).get('active'):return
        verified=self.terminal_evidence(row)
        with self.store.edit(key,lease=lease) as (db,current):
            current['agent_context'].append(feedback)
            if not verified and getattr(world,'episode',None):
                # Operations are appended in native submission order. Read inputs only for this turn.
                new=[]
                for ident in current['operation_refs'][len(row['operation_refs']):]:
                    item=db.execute("SELECT n.body,i.body FROM native_operations n "
                        "LEFT JOIN native_inputs i ON n.id=i.id WHERE n.acb=? AND n.id=?",(key,ident)).fetchone()
                    if item:
                        op=json.loads(item[0])
                        if op['capability']!='llm.chat':
                            new.append(dict(op,params=json.loads(item[1]) if item[1] else {}))
                error=execution_outcome(current,world,new)
                if error:
                    current.update(status='FAILED',agent_phase='ARCHIVED',error=error)
                    self.store.event(db,key,'agent.no_progress',error)
                    return
            # Equal requests with equal physical evidence are not new progress, even if a
            # provider chose new call IDs or a camera minted another artifact identifier.
            import hashlib, re
            def normalize(value):
                if isinstance(value,list):return [normalize(v) for v in value]
                if isinstance(value,dict):
                    if value.get('type')=='text' and isinstance(value.get('text'),str):
                        try:return normalize(json.loads(value['text']))
                        except ValueError:pass
                    if value.get('type')=='image_artifact':
                        frame=self.kernel.config.root/'var/data/photos'/value['artifact_id']/'frame.jpg'
                        if not frame.is_file():return 'image'
                        digest=hashlib.sha256(frame.read_bytes())
                        depth=frame.with_name('rgbd.npz')
                        if depth.is_file():digest.update(depth.read_bytes())
                        return digest.hexdigest()
                    return {k:normalize(v) for k,v in value.items() if k not in
                            ('id','call_id','acquired_at','requested_at','received_age_s','elapsed_s',
                             'snapshot_time','remaining_budget','graph_revision','state_revision')}
                if isinstance(value,str):return re.sub(r'[0-9a-f]{32}', '<ref>', value)
                return value
            request=locals().get('decision',reply['content'])
            content=feedback.get('content','')
            if isinstance(content,str):
                try:content=json.loads(content)
                except ValueError:pass
            evidence=content
            if isinstance(content,dict) and 'snapshot' in content:
                snap=content['snapshot']
                evidence={'result':content.get('result'),'errors':snap.get('errors'),
                          'pending_evidence':snap.get('evidence_wait'),'progress':snap.get('verified_progress')}
            signature=hashlib.sha256(json.dumps(normalize([request,evidence]),sort_keys=True).encode()).hexdigest()
            book=current.get('grasp_recovery',{})
            resume=book.get('resume_check')
            if resume:
                if (sum(map(len,book['attempts'].values()))>resume['attempts']
                        or set(book['completed'])-set(resume['completed'])):
                    book.pop('resume_check')
                else:
                    recovery_outcome(current,None)
                    from agentic.kernel.services.physical_evidence import RECOVERY_LIMITS
                    if book['stalls']>=RECOVERY_LIMITS['stalls']:
                        current.update(status='FAILED',agent_phase='ARCHIVED',error=dict(code='recovery_no_progress'))
                        return
            recent=current.setdefault('decision_outcomes',[])
            recent.append(signature)
            del recent[:-12]
            if recent.count(signature)>=3 and not verified:
                current.update(status='FAILED' if getattr(world,'episode',None) else 'WAITING_EVENT',agent_phase='NO_PROGRESS',
                               error={'code':'no_progress','reason':'Repeated equivalent decision and evidence'})
                self.store.event(db,key,'agent.no_progress',{'signature':signature})
            self.store.event(db,key,'agent.feedback',feedback)

            if verified:
                current.update(status='SUCCEEDED',agent_phase='ARCHIVED',error=None,evidence_refs=verified,
                               verified_progress={**current['verified_progress'],current['current_goal']:verified})
                self.store.event(db,key,'acb.completed',{'evidence':verified})

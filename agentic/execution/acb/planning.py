"""One durable planning context per ACB. The Kernel owns every external call."""
import asyncio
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
Use dictionary keys from returns in the registered SDK metadata. No imports,
loops or arbitrary Python methods. Camera images in llm.chat use {"type":"image_artifact","artifact_id":id}.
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
If holding is confirmed but a motion missed, repair only the remaining path. If retention is uncertain supplement evidence in place.
Use the pose angles returned with each candidate or waypoint. You can request verification of a relation
on a fresh image with earlier tracked IDs. Uncertain identities need new measurements.
For physical changes use evidence.verify with a fresh observation_id or artifact_id. An optional predicate checks an intermediate effect. WAIT or ASK_USER takes "reason". ABORT requires "reason".
You may continue discovery, repair a failed plan, or request missing evidence within the available budget.
If the simulator disconnects during a motion, keep motion uncertainty and isolation. Request evidence.terminal_frame;
if a post-command frame is available, request evidence.verify on that artifact with no intermediate effect for the original user goal. If the final view is occluded, evidence.terminal_frame(view='sequence') can supply the final command's public RGB sequence. Keep uncertainty when the view cannot establish the goal.
All inference and effects go through Kernel operations. Do not invent devices, operations, measurements or facts."""


LADDER_POLICY = """For LADDER use only SDK calls in your own Python Policy. Plan the current transfer from one snapshot and its source and destination instance IDs.
Always plan a complete transfer including the destination before picking up. Never omit the destination, even if a request failed. Never close for a transfer without a checked operation_plan. When grasp.plan returns PASS, use its operation_plan immediately. Use position_m, orientation_xyzw, speed_scale of each waypoint with robot.move_tip. Require target_reached before using the next planned waypoint. If inspection completed and actually lifted but missed its setpoint, still verify payload_held. On PASS there, obtain a fresh placement.plan from the measured pose before any transfer. Never continue the original route from a missed pose. If path.get("approach_via") is present, first execute that exact intermediate robot.move_tip and check target_reached before approach. Never shortcut this path. Follow approach, contact, close with robot.set_gripper(opening=0, settle_steps=path["close_steps"]), then inspection in one policy. Capture robot.snapshot() at contact before closing and again after closure before lifting. These two passive views are automatically joined to the lift verification. No model turn or re-localization between actions. A stable command_completed closure can stop on the object without target_reached. No routine confirm_stationary or intervening re-localization. Do not open an already open gripper.
Verify payload_held with the post-lift snapshot, original before_artifact_id, source name as target and original instance_id. If the held status is UNKNOWN, keep closed. In that explicit conditional branch only, a non-null observation_waypoint in the receipt permits moving to that exact already checked next waypoint, then snapshot and verify again. Do not repeat the waypoint if verified. Without a permitted waypoint or new physical evidence, WAIT and report the blocker. Do not re-query the same scene. Never reopen merely because the target is hidden. FAIL concerns the intended target. If another payload is possible keep closed and report the blocker. After confirmed loss and a safe reset, reobserve and use recovery_from with a different candidate.
If already holding a verified payload and a checked route is missing or invalid, use sdk.placement.plan(before=current_artifact_id,instance_id=source_id,destination_id=dest_id) for a new operation_plan bound to this grip. Do not repeat pickup.
On PASS, follow any clearance present, transit and release in the checked plan without repeated semantic checks during normal transport. At the reached release pose use robot.set_gripper(opening=1.0, settle_steps=path["open_steps"]), check full release, use retreat, then verify supported_by with the fresh image and that source and destination IDs. Release at the planned height above the region, never insert further. Opening alone is not placement. Check the object separated from the fingers and came to rest on the region using fresh world state and supported_by. Allow adjacent or stacked objects if the goal is satisfied. Recheck prior goals on the new view before finishing. If a drop missed, reobserve that object and request a fresh full plan with retry_release=True for another interior site. Preserve verified progress. Never use another object's evidence.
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

    async def call(self,row,owner,name,params,timeout=None):
        key=row['acb_id']
        if name=='llm.chat':
            return await self.infer(row,params['messages'],owner,structured=False)
        ident=self.kernel.scheduler.submit(key,name,params,owner=owner,source_node=owner['node_id'],timeout=timeout)
        graph=self.kernel.graphs.get(key)
        if graph and owner['node_id'] and owner['call_id']==owner['node_id']:
            graph.operations[owner['node_id']]=ident
        result=await self.wait_op(key,ident)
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
            causes=[graph.operations[d] for d in n['dependencies'] if d in graph.operations]
            owner=self.owner(row,'dag_node',node,node,causes)
            timeout=graph.cache.get(n.get('timeout_binding'))
            return await self.call(row,owner,n['capability_id'],params,timeout)
        checkpoint=lambda g:self.checkpoint(key,lease,g)
        result=await graph.run(dispatch,checkpoint)
        if getattr(self.kernel,'world',None) and self.kernel.world.terminal_event(key):
            return message(dict(event='episode_ended',graph_revision=graph.revision))
        if graph.evidence_wait and self.kernel.config.vision.get('evidence_recovery',True):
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
        ops=[op for op in self.history(key) if op['owner'].get('graph_revision')==graph.revision]
        snapshot=graph.snapshot()
        payload=dict(result=result,graph_revision=graph.revision,operations=[
            {'id':o['id'],'capability':o['capability'],'state':o['state']} for o in ops])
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

    async def turn(self,key,lease):
        world=getattr(self.kernel,'world',None)
        event=world.terminal_event(key) if world else None
        if event:return await self.finish_episode(key,lease,event)
        with self.store.edit(key,lease=lease) as (db,row):
            row.update(status='RUNNING',agent_phase='PLANNING',agent_turn=row['agent_turn']+1)
            if not row['agent_context']:
                guidance=(LADDER_POLICY if self.kernel.config.robot.get('backend')=='ladder'
                          else 'For registered Apps you may also use await apps.run(...) and cite verified receipts.')
                if getattr(self.kernel,'world',None):
                    guidance=guidance.replace('Plan the current transfer from one snapshot and its source and destination instance IDs.',
                        'Plan the current transfer by persistent object_id and destination_object_id.').replace(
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
Never issue more physical commands after episode_ended. The kernel will assess the final public view."""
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
                    current.update(status={'ABORT':'FAILED','WAIT':'WAITING_EVENT','ASK_USER':'WAITING_HUMAN'}[action],agent_phase=action,
                                   error={'code':action.lower(),'message':str(decision.get('reason',''))})
                return
            else:
                raise AgenticError('decision','Unrecognized decision')
        except (AgenticError,ValueError,KeyError,TypeError) as e:
            feedback=message({'error':e.to_dict() if isinstance(e,AgenticError) else str(e)})
        event=world.terminal_event(key) if world else None
        if event:return await self.finish_episode(key,lease,event)
        verified=self.terminal_evidence(row)
        with self.store.edit(key,lease=lease) as (db,current):
            current['agent_context'].append(feedback)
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
            recent=current.setdefault('decision_outcomes',[])
            recent.append(signature)
            del recent[:-12]
            if recent.count(signature)>=3 and not verified:
                current.update(status='WAITING_EVENT',agent_phase='NO_PROGRESS',
                               error={'code':'no_progress','reason':'Repeated equivalent decision and evidence'})
                self.store.event(db,key,'agent.no_progress',{'signature':signature})
            self.store.event(db,key,'agent.feedback',feedback)

            if verified:
                current.update(status='SUCCEEDED',agent_phase='ARCHIVED',error=None,evidence_refs=verified,
                               verified_progress={**current['verified_progress'],current['current_goal']:verified})
                self.store.event(db,key,'acb.completed',{'evidence':verified})

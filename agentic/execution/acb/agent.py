"""Each tick advances one durable checkpoint. Only the Kernel dispatches Operations."""
import asyncio
import hashlib
import json
import time

from agentic.execution.compiler import compile_artifact
from agentic.execution.planner import parent_policy
from agentic.sdk.errors import AgenticError
from agentic.sdk.schema import validate
from .contracts import CRITERIA
from .ledger import exhausted, remaining, charge
from .store import uid
from .memory import AgentMemory
from .reconciliation import bindings, evidenced, observation_source


class ExecutionAgent:
    def __init__(self,store,adapter):
        self.store,self.adapter=store,adapter
        self.memory=AgentMemory(store)

    def transition(self,db,row,status,phase,event,**payload):
        row.update(status=status,agent_phase=phase)
        self.store.event(db,row['acb_id'],event,dict(status=status,phase=phase,**payload))

    async def plan(self,key,lease):
        row=self.store.read(key)
        observer=getattr(self.adapter,'scene',None)
        if observer and (observer.enabled or row.get('sdk_checks')):
            with self.store.edit(key,lease=lease) as (db,row):
                if row['desired']!='RUNNING':
                    return
                charge(row)
                self.transition(db,row,'RUNNING','OBSERVING','agent.scene_requested')
            def reserve_model():
                with self.store.edit(key,lease=lease) as (_,current):
                    charge(current,model_calls=1,tokens=16384)
            scene=await self.adapter.scene.observe(row,reserve_model,self.adapter.plan)
            with self.store.edit(key,lease=lease) as (db,row):
                if row['desired']!='RUNNING':
                    return
                row['planning_scene']=scene
                row['acceptance_criteria']=scene['criteria']
                row['spent']['tokens']+=scene['usage_tokens']-scene['reservation']
                self.store.event(db,key,'agent.scene_observed',dict(sensor_task=scene['sensor_task'],
                    artifact_id=scene['photo']['artifact_id'],depth_task=scene['depth_task'],model=scene['model']))
        messages=self.adapter.prompt(row)
        prompt_bound=len(json.dumps(messages,ensure_ascii=False).encode())+64
        content = messages[-1]['content'] if messages else '{}'
        if isinstance(content, list):
            prompt_bound += 16384
            content = next(part['text'] for part in content if part['type'] == 'text')
        with self.store.edit(key,lease=lease) as (db,row):
            if row['desired']!='RUNNING':
                return
            output_bound=min(8192,row['budget']['tokens']-row['spent']['tokens']-prompt_bound)
            if output_bound<1 or exhausted(row,'revisions'):
                raise AgenticError('budget','Insufficient planning budget')
            reservation=prompt_bound+output_bound
            charge(row,model_calls=1,tokens=reservation)
            self.transition(db,row,'RUNNING','REPLANNING' if row['current_policy_revision'] else 'PLANNING',
                            'agent.planning',token_reservation=reservation)
        reply=await self.adapter.plan(row,messages,output_bound)
        source,proposed=parent_policy(reply)
        with self.store.edit(key,lease=lease) as (db,row):
            usage=reply.get('usage',{}).get('total_tokens')
            if type(usage) is int and usage>=0:
                row['spent']['tokens']+=usage-reservation
                if row['spent']['tokens']>row['budget']['tokens']:
                    self.transition(db,row,'FAILED','ARCHIVING','acb.failed',reason='provider_token_budget')
                    return
            criteria=row['acceptance_criteria'] or validate(proposed,CRITERIA)
            facts=json.loads(content)
            row['planning_inputs']=dict(
                skills={s['kind']+'/'+s['id']:hashlib.sha256(s['content'].encode()).hexdigest() for s in facts.get('skills',[])},
                apps={a['id']:a.get('execution',{}).get('version') for a in facts.get('apps',[])},
                prompt_sha256=hashlib.sha256(json.dumps(messages,sort_keys=True).encode()).hexdigest())
            row.update(draft=source,acceptance_criteria=criteria)
            self.transition(db,row,'RUNNING','COMPILING','policy.checkpointed')

    def compile(self,row,db):
        source=row['draft']
        caps,apps=self.adapter.catalogs()
        artifact=compile_artifact(source,caps,apps)
        if row['current_policy_revision']:
            allowed=[(name,params) for name,params in row['remaining_bindings']]
            calls=bindings(source)
            if not calls or any(call not in allowed for call in calls) or any(calls.count(call)>1 for call in calls):
                raise AgenticError('reconcile','Replan attempted an unverified or repeated binding')
        charge(row,revisions=1)
        self.store.add_child(db,row,source,artifact.snapshot(),bool(row['current_policy_revision']))
        del row['draft']

    def dispatch(self,row,db,child,inspect):
        prefix='observation' if inspect else 'execution'
        field='observation_task_id' if inspect else 'kernel_task_id'
        if inspect and child['checkpoint']!='observation_intent':
            child['observation_request_id']='observe-'+uid()
        request=child['observation_request_id'] if inspect else child['sub_acb_id']
        if child['checkpoint']==prefix+'_intent':
            task_id=self.adapter.lookup(row,request)
            if not task_id:
                raise AgenticError('uncertain_dispatch','Dispatch intent has no authoritative Kernel receipt')
        else:
            # Persist intent in a separate transaction before crossing the Kernel boundary.
            child['checkpoint']=prefix+'_intent'
            child[prefix+'_attempt']=row['attempt_id']
            child[prefix+'_epoch']=row['agent_epoch']
            if not inspect:
                child['agent_epoch']=row['agent_epoch']
            self.store.save_child(db,child)
            self.store.event(db,row['acb_id'],prefix+'.intent',dict(sub_acb_id=child['sub_acb_id'],
                             attempt_id=row['attempt_id'],agent_epoch=row['agent_epoch']))
            return False
        child.update({field:task_id,'checkpoint':prefix+'_running'})
        self.store.save_child(db,child)
        self.store.event(db,row['acb_id'],prefix+'.attached',{'kernel_task_id':task_id})
        return True

    def submit_intent(self,key,lease,inspect):
        with self.store.edit(key,lease=lease) as (db,row):
            child=self.store.child(row['current_execution_id'],db)
            if row['desired']!='RUNNING':
                # This process knows it has not crossed the submission boundary.
                child['checkpoint']='reconcile' if inspect else 'prepared'
                self.store.save_child(db,child)
                return
            charge(row)
            source=child['observation_source'] if inspect else child['source']
            task_id=self.adapter.submit(row,child,source,inspect)
            field='observation_task_id' if inspect else 'kernel_task_id'
            prefix='observation' if inspect else 'execution'
            child.update({field:task_id,'checkpoint':prefix+'_running'})
            self.store.save_child(db,child)
            self.transition(db,row,'RECONCILING' if inspect else 'RUNNING','RECOVERING' if inspect else 'MONITORING',
                            prefix+'.started',kernel_task_id=task_id,sub_acb_id=child['sub_acb_id'])

    def commit_evidence(self,db,row,child,report,task_id):
        for record in report.get('receipts',[]):
            result=record['result']
            criterion=result['criterion']
            if criterion in row['acceptance_criteria'] and result['effect_verified'] and evidenced(report,record):
                attempt=child.get('observation_attempt',child['execution_attempt']) if task_id==child.get('observation_task_id') else child['execution_attempt']
                proof=dict(sub_acb_id=child['sub_acb_id'],kernel_task_id=task_id,attempt_id=attempt,
                           policy_revision=child['policy_revision'],app_id=record['app_id'],app_version=record['app_version'],
                           evidence_refs=result['evidence_refs'],verifier=result['verifier'],criterion=criterion)
                row['verified_progress'][criterion]=proof
                self.store.event(db,row['acb_id'],'evidence.committed',proof)
                self.memory.append(db,row['acb_id'],'evidence',proof,child['sub_acb_id'])

    def finish(self,db,row,child,snapshot,inspect,native=None):
        report=snapshot['report']
        state=snapshot['acb']['state'].upper()
        task_id=child['observation_task_id' if inspect else 'kernel_task_id']
        if inspect:
            child['reconciliation']=report
            child.setdefault('observation_history',[]).append({'task_id':task_id,'request_id':child['observation_request_id']})
        else:
            child.update(report=report,status=state,finished_at=time.time(),source_trace=snapshot['acb'].get('graph',{}))
        safe=state=='SUCCEEDED' and report.get('ok') and not self.adapter.quarantine()
        receipts=report.get('receipts',[])
        if (not inspect and safe and not receipts and row.get('planning_scene') and
                row['desired']=='RUNNING' and not row.get('expired') and native is None):
            child['checkpoint']='native_verify'
            self.store.save_child(db,child)
            self.transition(db,row,'RECONCILING','VERIFYING','agent.native_verification_requested')
            return
        if native is not None and safe:
            proofs,observation=native
            row['last_observation']=child['native_verification']=observation
            for criterion in row['acceptance_criteria']:
                row['verified_progress'].pop(criterion,None)
            for criterion,proof in proofs.items():
                proof.update(sub_acb_id=child['sub_acb_id'],kernel_task_id=task_id,
                             attempt_id=child['execution_attempt'],policy_revision=child['policy_revision'])
                row['verified_progress'][criterion]=proof
                self.store.event(db,row['acb_id'],'evidence.committed',proof)
                self.memory.append(db,row['acb_id'],'evidence',proof,child['sub_acb_id'])
        if safe:
            self.commit_evidence(db,row,child,report,task_id)
        complete=bool(row['acceptance_criteria']) and set(row['acceptance_criteria'])<=row['verified_progress'].keys()
        observed_failure=native is not None and safe and 'not_met' in native[1].get('assessments',{}).values()
        handoff=any(r['result']['handoff_required'] for r in receipts)
        if not inspect:
            child['outcome']=('HANDOFF_REQUIRED' if handoff else 'COMPLETED' if safe and complete else
                              'FAILED' if state=='FAILED' or observed_failure else 'UNKNOWN')
            row['last_execution']=dict(sub_acb_id=child['sub_acb_id'],outcome=child['outcome'],error=report.get('error'),
                handoffs=[dict(app_id=r['app_id'],reason=r['result'].get('failure_type'),
                               adaptations=r['result'].get('local_adaptations',[])) for r in receipts if r['result']['handoff_required']])
            event={'HANDOFF_REQUIRED':'execution.handoff','COMPLETED':'execution.completed','FAILED':'execution.failed','UNKNOWN':'execution.unknown'}
            self.store.event(db,row['acb_id'],event[child['outcome']],dict(sub_acb_id=child['sub_acb_id'],kernel_task_id=task_id))
            self.memory.append(db,row['acb_id'],'episode',dict(policy_revision=child['policy_revision'],
                outcome=child['outcome'],kernel_task_id=task_id,attempt_id=child['execution_attempt'],
                error=report.get('error'),elapsed_s=child['finished_at']-child['created_at']),child['sub_acb_id'])
        child['checkpoint']='archived'
        if row['desired']=='CANCELLED' or row.get('expired'):
            uncertain=state in {'CLEANUP_FAILED','INTERRUPTED'} or self.adapter.quarantine() or snapshot['acb'].get('last_motion_resources')
            status='WAITING_HUMAN' if uncertain else 'FAILED' if row.get('expired') else 'CANCELLED'
            self.transition(db,row,status,'ARCHIVING','acb.'+status.lower())
        elif self.adapter.quarantine() or state=='CLEANUP_FAILED':
            self.transition(db,row,'WAITING_HUMAN','RECOVERING','agent.blocked',reason='resource_quarantine')
        elif inspect:
            facts=report.get('result',{})
            expected=child.get('inspection_bindings') or bindings(child['source'])
            valid=safe and isinstance(facts,dict) and all(facts.get(n) for n in ('robot.arm_pose','robot.gripper_state'))
            valid=valid and len(expected)==len(receipts)
            remaining=[]
            for (name,params),record in zip(expected,receipts):
                result=record['result']
                matches=(record['app_id']==name and {k:v for k,v in record['params'].items() if k!='mode'}==
                         {k:v for k,v in params.items() if k!='mode'})
                valid=valid and matches and evidenced(report,record) and result['criterion'] in row['acceptance_criteria']
                if not result['effect_verified']:
                    row['verified_progress'].pop(result['criterion'],None)
                    valid=valid and result.get('safe_to_retry') is True
                    remaining.append([name,params])
            self.store.event(db,row['acb_id'],'agent.reconciled',dict(kernel_task_id=task_id,confirmed=bool(valid),remaining=remaining))
            row['last_observation']=dict(kernel_task_id=task_id,confirmed=bool(valid),observed_at=time.time(),
                measurements=facts if isinstance(facts,dict) else {},remaining=remaining)
            self.memory.append(db,row['acb_id'],'decision',dict(kind='reconcile',confirmed=bool(valid),
                remaining=remaining,kernel_task_id=task_id),child['sub_acb_id'])
            if valid and not remaining and set(row['acceptance_criteria'])<=row['verified_progress'].keys():
                self.transition(db,row,'SUCCEEDED','ARCHIVING','acb.completed')
            elif valid and remaining:
                row.update(current_execution_id=None,remaining_bindings=remaining)
                self.transition(db,row,'RUNNING','REPLANNING','agent.replanning')
            else:
                self.transition(db,row,'WAITING_HUMAN','RECOVERING','agent.blocked',reason='unverified_scene')
        elif safe and complete and not handoff:
            # Verify coexisting outcomes after the last placement could have disturbed an earlier one.
            check=[]
            for sibling in self.store.children(row['acb_id'],db):
                history=report if sibling['sub_acb_id']==child['sub_acb_id'] else sibling['report'] or {}
                for item in history.get('receipts',[]):
                    binding=[item['app_id'],item['params']]
                    if item['result']['effect_verified'] and binding not in check:
                        check.append(binding)
            if len(check)>1:
                child.update(checkpoint='verify',inspection_bindings=check)
                self.transition(db,row,'RECONCILING','VERIFYING','agent.verification_requested')
            else:
                self.transition(db,row,'SUCCEEDED','ARCHIVING','acb.completed')
        elif observed_failure:
            self.transition(db,row,'FAILED','ARCHIVING','acb.failed',reason='observed_criteria_not_met')
        elif native is not None:
            self.transition(db,row,'WAITING_HUMAN','VERIFYING','agent.blocked',reason='inconclusive_native_observation')
        elif handoff or state in {'FAILED','INTERRUPTED','CANCELLED'}:
            child['checkpoint']='reconcile'
            self.transition(db,row,'RECONCILING','RECOVERING','agent.reconciliation_requested')
        else:
            self.transition(db,row,'WAITING_HUMAN','VERIFYING','agent.blocked',reason='missing_acceptance_evidence')
        self.store.save_child(db,child)

    async def tick(self,key,lease):
        action=None
        row=self.store.read(key)
        child=self.store.child(row['current_execution_id']) if row['current_execution_id'] else None
        if child and child['checkpoint']=='native_verify' and row['desired']=='RUNNING':
            scene=getattr(self.adapter,'scene',None)
            if scene is None:
                raise AgenticError('vision_config','Native verification needs the configured observation provider')
            with self.store.edit(key,lease=lease) as (db,row):
                charge(row)
                if scene.needs_visual(row):
                    charge(row,model_calls=1,tokens=16384)
            native=await scene.verify(row,child['report'])
            with self.store.edit(key,lease=lease) as (db,row):
                if row['desired']!='RUNNING':
                    return
                charge(row)
                if scene.needs_visual(row):
                    row['spent']['tokens']+=native[1]['usage_tokens']-16384
                child=self.store.child(row['current_execution_id'],db)
                self.finish(db,row,child,self.adapter.report(child['kernel_task_id']),False,native)
            return
        if child and child['checkpoint'].endswith('_running'):
            inspect=child['checkpoint']=='observation_running'
            task_id=child['observation_task_id' if inspect else 'kernel_task_id']
            snapshot=self.adapter.report(task_id)
            cancel=row['desired']=='CANCELLED' or row.get('expired') or time.time()>=row['deadline']
            if not snapshot['done'] and not cancel and child.get('live_state')==snapshot['acb']['state']:
                return
            with self.store.edit(key,lease=lease) as (db,row):
                child=self.store.child(child['sub_acb_id'],db)
                if cancel and row['desired']!='CANCELLED':
                    row['expired']=True
                if snapshot['done']:
                    self.finish(db,row,child,snapshot,inspect)
                else:
                    if cancel:
                        self.adapter.cancel(task_id)
                    child['live_state']=snapshot['acb']['state']
                    if not inspect:
                        child['status']=child['live_state'].upper()
                    self.store.save_child(db,child)
                    self.store.event(db,key,'execution.progress',dict(kernel_task_id=task_id,state=child['live_state']))
            return
        with self.store.edit(key,lease=lease) as (db,row):
            if child and child['checkpoint'].endswith('_intent'):
                self.dispatch(row,db,child,child['checkpoint']=='observation_intent')
                return
            if row['desired']=='CANCELLED':
                uncertain=child and (self.adapter.quarantine() or child.get('status') in ('INTERRUPTED','CLEANUP_FAILED'))
                if uncertain:
                    self.transition(db,row,'WAITING_HUMAN','RECOVERING','agent.blocked',reason='stop_unconfirmed')
                else:
                    if child and child['checkpoint']=='prepared':
                        child.update(status='CANCELLED',checkpoint='archived')
                        self.store.save_child(db,child)
                    self.transition(db,row,'CANCELLED','ARCHIVING','acb.cancelled')
            elif row['desired']=='PAUSED':
                self.transition(db,row,'PAUSED',row['agent_phase'],'acb.paused')
            elif not child:
                if 'draft' in row:
                    self.compile(row,db)
                else:
                    action='plan'
            elif child['checkpoint'] in ('prepared','reconcile','verify'):
                inspect=child['checkpoint']!='prepared'
                if inspect:
                    charge(row,recoveries=int(child['checkpoint']=='reconcile'))
                    caps,apps=self.adapter.catalogs()
                    child['observation_source']=observation_source(child,{a['id']:a for a in apps},{c['name'] for c in caps})
                self.dispatch(row,db,child,inspect)
                action='inspect' if inspect else 'submit'
            else:
                self.transition(db,row,'WAITING_HUMAN','VERIFYING','agent.blocked',reason='archived_execution')
        if action=='plan':
            await self.plan(key,lease)
        elif action:
            self.submit_intent(key,lease,action=='inspect')

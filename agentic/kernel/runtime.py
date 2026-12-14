"""Kernel lifecycle; networking, tasks and scheduling have separate owners."""
import asyncio
import os
from agentic.config import new_token
from agentic.protocol.codec import MAX_MESSAGE
from agentic.kernel.bootstrap import Components
from agentic.kernel.scheduler import Scheduler
from agentic.kernel.tasks import Tasks
from agentic.kernel.gateway import Gateway
class Kernel:
    def __init__(self,config):
        self.config=config
        components=Components(config);self.catalog=components.catalog;self.robot=components.robot;self.memory=components.memory
        self.scheduler=Scheduler(self.catalog,allow_motion=config.robot.get('allow_motion',False),
            require_motion_confirmation=config.robot.get('require_motion_confirmation',True),
            timeout=config.call_timeout,audit=config.root/'var/log/operations.jsonl',
            policy=config.kernel.get('scheduling','fifo'),capacities=config.kernel.get('resources',{}),
            cleanup_timeout=config.kernel.get('cleanup_timeout',8),queues=config.kernel.get('queues'),
            queue_timeout=config.kernel.get('queue_timeout',300))
        import json
        from agentic.config import private_write
        fault_path=config.root/'var/data/resource_faults.json'
        if fault_path.exists():self.scheduler.resources.quarantined.update(json.loads(fault_path.read_text()))
        self.scheduler.resources.on_change=lambda:private_write(fault_path,json.dumps(self.scheduler.resources.quarantined))
        self.tasks=Tasks(config,self.scheduler);
        from agentic.kernel.models import Models
        self.models=Models(self);self.gateway=Gateway(self)
        self.scheduler.model_submit=self.models.submit_sdk
        from agentic.execution.acb.manager import ACBManager
        from agentic.kernel.services.discovery import Discovery
        self.acbs=ACBManager(self)
        self.world=None
        if config.robot.get('backend')=='ladder' and config.vision.get('sam3_video_root'):
            from agentic.kernel.services.world_state import WorldState
            self.world=WorldState(self,config.vision['sam3_video_root'])
        self.discovery=Discovery(self)
        self.tasks.refresh_extensions=self.discovery.refresh
        self.scheduler.check_owner=self.acbs.check_owner
        from agentic.kernel.effects import EffectState
        def instance(device):
            if device=='ladder':
                socket_path=config.root/'var/run/ladder-device.sock'
                if socket_path.exists():return device+':'+str(socket_path.stat().st_ctime_ns)
            return device
        self.effects=EffectState(self.acbs.store,instance,self.world)
        self.scheduler.effect_state=self.effects
        self.scheduler.on_submit=self.operation_input
        self.scheduler.on_event=self.operation_event
        self.graphs={}
        self.retained_operations={}

        self.token=new_token();self.server=None;self.watchdog=None;self.stop_requested=asyncio.Event()

    def get_execution_snapshot(self,key):
        from agentic.execution.acb.ledger import remaining
        import time
        row=self.acbs.store.read(key)
        graph=self.graphs.get(key)
        snapshot=graph.snapshot() if graph else dict(row.get('execution_state') or {})
        operations=self.acbs.agent.history(key)
        snapshot.update(original_goal=row['original_goal'],current_goal=row['current_goal'],constraints=row['goal_constraints'],
                        verified_progress=row['verified_progress'],policy=row.get('policy'),graph=graph.graph if graph else None,
                        acb_id=key,operation_history=operations,evidence_refs=row['evidence_refs'],
                        remaining_budget={k:remaining(row,k) for k in row['budget']},
                        current_resources={'held':list(self.scheduler.resources.held),
                                           'quarantined':dict(self.scheduler.resources.quarantined)},
                        last_robot_observations=[o for o in operations if o['kind'] in ('query','artifact')
                                                 and o['capability'].startswith('robot.')][-4:],
                        snapshot_time=time.time())
        with self.acbs.store.connection() as db:
            import json
            snapshot['device_effects']=[json.loads(rec[0]) for rec in db.execute(
                'SELECT body FROM device_effects WHERE device=?',(self.effects.device_instance('ladder'),))]
            last_motion=db.execute("SELECT MAX(json_extract(body,'$.started_at')) FROM native_operations WHERE "
                                   "json_extract(body,'$.kind')='command' AND json_extract(body,'$.capability') LIKE 'robot.%'").fetchone()[0]
        if last_motion:
            for predicate,fact in snapshot['verified_progress'].items():
                if isinstance(fact,dict) and fact.get('status')=='VERIFIED' and (fact.get('observed_at') or 0)<=last_motion:
                    snapshot['verified_progress'][predicate]={**fact,'status':'NEEDS_RECHECK'}
        for state in ('SUCCEEDED','READY','RUNNING','PENDING','FAILED','BLOCKED','SKIPPED','UNKNOWN','WAITING_EVIDENCE'):
            name='completed' if state=='SUCCEEDED' else state.lower()
            snapshot[name+'_nodes']=[k for k,s in snapshot.get('states',{}).items() if s==state]
        return snapshot

    def validate_retained_inputs(self,key,old,new):
        """Retain execution history. Prevent stale measurements feeding a future effect."""
        import json
        from agentic.sdk.errors import AgenticError
        with self.acbs.store.connection() as db:
            last=db.execute("SELECT MAX(json_extract(body,'$.started_at')) FROM native_operations "
                            "WHERE json_extract(body,'$.kind')='command' AND json_extract(body,'$.capability') LIKE 'robot.%'").fetchone()[0]
            if not last:return
            stale=set()
            history={o['id']:o for o in self.acbs.agent.history(key)}
            for k in new.topology:
                n=new.nodes[k]
                cap=n.get('capability_id','')
                prior=new.retained_from.get(k)
                if prior is not None and new.states[k]=='SUCCEEDED':
                    op=history.get(new.operations.get(k))
                    if op and (cap.startswith(('perception.','grasp.','motion.','placement.','push.'))
                            or cap in ('robot.snapshot','robot.arm_pose','robot.pixel_to_base','evidence.bind_targets')):
                        if (op.get('started_at') or 0)<=last:stale.add(k)
                unsafe=stale.intersection(n['inputs'])
                bindings=n.get('input_bindings',{})
                # A stable handle is safe only at an interface that remeasures it
                # on its separately validated current frame.
                if cap=='perception.locate':
                    unsafe.discard(bindings.get('object_id'))
                relation=(cap=='geometry.spatial_relation' or (cap=='evidence.verify'
                          and new.nodes.get(bindings.get('effect'),{}).get('value')=='supported_by'))
                if relation:
                    unsafe.difference_update([bindings.get('instance_id'),bindings.get('destination_id')])
                if cap=='evidence.verify' and 'effect' in n.get('input_bindings',{}):
                    bindings=n['input_bindings']
                    if new.nodes[bindings['effect']].get('value')=='tip_at':
                        # A previously commanded waypoint is the expected value, not an observation
                        # of the current tip. This verifier always takes a fresh independent reading.
                        unsafe.discard(bindings.get('position_m'))
                if not unsafe:continue
                if n['kind']=='call':
                    if new.states[k] not in ('SUCCEEDED','SKIPPED'):
                        raise AgenticError('stale_evidence','Re-observe or replace the stale input before dispatch',
                                           {'node':k,'historical_inputs':sorted(unsafe)})
                else:
                    stale.add(k)

    def submit_graph(self,key,source,owner,*,base_graph_revision=0,base_state_revision=0,invalid=(),preserve=None):
        from agentic.execution.acb.ledger import charge, remaining
        from agentic.execution.native_ir import compile_graph
        from agentic.kernel.taskgraph import TaskGraph
        from agentic.sdk.errors import AgenticError
        self.acbs.check_owner(owner)
        if owner.get('acb_id')!=key:raise AgenticError('unauthorized','Graph owner mismatch')
        apps=self.discovery.refresh()
        compiled=compile_graph(source,self.catalog.describe(),apps)
        for n in compiled['nodes'].values():
            if n['kind']=='call':
                self.scheduler.permissions.check(self.catalog.get(n['capability_id']))
        old=self.graphs.get(key)
        prior_failures=[k for k,v in old.states.items() if v in {'FAILED','UNKNOWN','CANCELLED'}] if old else []
        if old:
            if not set(invalid)<=old.nodes.keys():
                raise AgenticError('graph_revision','Invalidated node ID is not present in the base revision')
            graph,retained=old.revise(compiled,base_graph_revision,base_state_revision,invalid,preserve=preserve)
            self.validate_retained_inputs(key,old,graph)

        elif base_graph_revision or base_state_revision:
            raise AgenticError('conflict','No active graph at this revision')
        else:
            graph,retained=TaskGraph(compiled),[]
        lease=owner['attempt_id'],owner['agent_epoch']
        with self.acbs.store.edit(key,lease=lease) as (db,row):
            state=row['execution_state'] or {}
            if (row['graph_revision'],state.get('state_revision',0))!=(base_graph_revision,base_state_revision):
                raise AgenticError('conflict','Durable graph advanced during planning')
            charge(row,revisions=1,**({'recoveries':1} if prior_failures else {}))
            checks=[k for k,n in compiled['nodes'].items() if n.get('capability_id')=='evidence.verify']
            row['verification_budget']={'potential_checks':checks,
                'model_calls_remaining':remaining(row,'model_calls'),
                'deterministic_geometry_available':'perception.compare_instance' in self.catalog.capabilities}
            row.update(graph_revision=graph.revision,policy_revision=graph.revision,current_policy_revision=graph.revision,
                       agent_phase='EXECUTING',policy=source,execution_state=graph.snapshot())
            self.acbs.store.event(db,key,'graph.committed',dict(source=source,graph=compiled,retained=retained,
                                  prior_failed_nodes=prior_failures,retained_from=getattr(graph,'retained_from',{}),preserve=preserve or {},invalid=list(invalid),
                                  completed_reused=[k for k in retained if graph.states[k]=='SUCCEEDED'],
                                  ready_reused=[k for k in retained if graph.states[k]=='READY']))
        if old:
            for k in retained:
                if graph.states[k]=='RUNNING' and k in old.operations:
                    self.retained_operations[old.operations[k]]=graph.revision
            # The in-flight driver's completion callbacks retain their graph object.
            old.__dict__.update(graph.__dict__)
            graph=old
        self.graphs[key]=graph
        return graph

    def commit_graph_revision(self,key,source,owner,base_graph_revision,base_state_revision,invalid=()):
        return self.submit_graph(key,source,owner,base_graph_revision=base_graph_revision,
                                 base_state_revision=base_state_revision,invalid=invalid)

    def operation_input(self,op,params):
        if op.owner and op.owner.get('agent_epoch'):
            import json
            with self.acbs.store.edit(op.task_id,lease=(op.owner['attempt_id'],op.owner['agent_epoch'])) as (db,row):
                db.execute('INSERT INTO native_inputs VALUES(?,?)',(op.id,json.dumps(params,ensure_ascii=False)))
                db.execute('INSERT INTO native_operations VALUES(?,?,?)',(op.id,op.task_id,json.dumps(op.to_dict())))
                row['operation_refs'].append(op.id)

    def operation_event(self,op):
        self.tasks.operation_event(op)
        if op.owner and op.owner.get('agent_epoch'):
            import json
            with self.acbs.store.transaction() as db:
                db.execute('INSERT OR REPLACE INTO native_operations VALUES(?,?,?)',
                           (op.id,op.task_id,json.dumps(op.to_dict(),ensure_ascii=False)))

                if op.finished_at is not None:
                    from agentic.execution.acb.context import remember_operation
                    remember_operation(db,self.acbs.store,op,getattr(self.world,'episode',None))
                value=op.result
                cap=self.catalog.capabilities.get(op.capability)
                physical=(cap.metadata or {}).get('physical_contract',{}) if cap else {}
                if op.state=='running' and physical.get('device'):
                    device=self.effects.device_instance(physical['device'])
                    # Compare evidence scope while journalling the dispatched physical action.
                    candidates=db.execute("SELECT id,body FROM parents WHERE EXISTS "
                        "(SELECT 1 FROM json_each(parents.body,'$.verified_progress') AS fact "
                        "WHERE fact.type='object' AND json_extract(fact.value,'$.status')='VERIFIED' "
                        "AND json_extract(fact.value,'$.device_instance')=?)",(device,)).fetchall()
                    for task,body in candidates:
                        saved=json.loads(body)
                        for fact in saved['verified_progress'].values():
                            if isinstance(fact,dict) and fact.get('device_instance')==device and fact.get('status')=='VERIFIED':
                                # A checked local recovery does not restart previously verified placements.
                                book=saved.get('grasp_recovery',{})
                                if task==op.task_id and book.get('active') and any(
                                        v['operation'] in fact.get('operation_refs',[])
                                        for v in book['completed'].values()):continue
                                fact.update(status='NEEDS_RECHECK',invalidated_by=op.id)
                        saved['revision']+=1
                        self.acbs.store.event(db,task,'goal.recheck',{'operation_id':op.id,'device_instance':device})
                        db.execute('UPDATE parents SET revision=?,body=? WHERE id=?',(saved['revision'],json.dumps(saved),task))
                if (op.capability=='evidence.verify' and op.state=='succeeded' and isinstance(value,dict)
                        and not value.get('service_error') and value.get('effect') in (None,'supported_by','tip_at') and value.get('goal') and value.get('source_operation_id')):
                    row=self.acbs.store.read(op.task_id,db)
                    predicate=value['goal']
                    if value.get('status')=='PASS' or predicate in row['verified_progress']:
                        record=dict(predicate=predicate,status={'PASS':'VERIFIED','FAIL':'FAILED'}.get(value['status'],'NEEDS_RECHECK'),
                                    operation_refs=[op.id,*value.get('source_operation_ids',[])],observed_at=value.get('acquired_at'),
                                    evidence_refs=value.get('artifact_ids',[]),verified_at=op.finished_at,
                                    device_instance=self.effects.device_instance(self.config.robot.get('backend','mock')))
                        row['verified_progress'][predicate]=record
                        self.acbs.store.event(db,op.task_id,'goal.observed',record)
                        row['revision']+=1
                        row['updated_at']=op.finished_at
                        db.execute('UPDATE parents SET revision=?,body=? WHERE id=?',(row['revision'],json.dumps(row),op.task_id))
                if op.state=='succeeded' and isinstance(value,dict) and value.get('artifact_id'):
                    provenance=dict(artifact_id=value['artifact_id'],operation_id=op.id,acb_id=op.task_id,
                                    acquired_at=value.get('acquired_at',op.finished_at),frame_id=value.get('frame_id'),
                                    scope={'session_id':op.owner['session_id'],'graph_revision':op.owner.get('graph_revision')})
                    db.execute('INSERT OR REPLACE INTO native_artifacts VALUES(?,?,?,?)',
                               (value['artifact_id'],op.id,op.task_id,json.dumps(provenance)))
            if self.world:
                self.world.on_operation(op)
                self.world.operation_notice(op)

    async def start(self):
        self.server = await asyncio.start_server(self.gateway.handle, "127.0.0.1", self.config.port, limit=MAX_MESSAGE)
        self.port = self.server.sockets[0].getsockname()[1]
        self.tasks.endpoint={"host":"127.0.0.1","port":self.port,"token":self.token}
        if self.world:self.world.start()
        self.acbs.start()
        return {"host": "127.0.0.1", "port": self.port, "token": self.token, "pid": os.getpid()}

    async def stop(self):
        if self.server:
            self.server.close()
            await self.server.wait_closed()
        if self.watchdog:
            self.watchdog.cancel()
            await asyncio.gather(self.watchdog, return_exceptions=True)
        await self.acbs.stop()
        if self.world:await self.world.close()
        await self.models.stop()
        await self.tasks.shutdown()
        await self.scheduler.shutdown()
        if self.discovery.sam3:
            await self.discovery.sam3.close()
        if self.discovery.graspgenx:
            await self.discovery.graspgenx.close()

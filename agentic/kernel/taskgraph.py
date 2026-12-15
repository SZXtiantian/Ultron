"""Kernel-owned DAG state. Dask-style successor release feeds the existing Scheduler."""
import asyncio
import copy
import json
import operator
from graphlib import TopologicalSorter
from agentic.sdk.errors import AgenticError


def scalar_product(left, right):
    """Bound numeric multiplication; sequences have no physical scalar semantics."""
    if any(type(v) not in (int,float) or not -1_000_000 <= v <= 1_000_000 for v in (left,right)):
        raise AgenticError('policy_value','Expected two bounded numeric scalars')
    return left * right

OPS = {'Add':operator.add,'Sub':operator.sub,'Mult':scalar_product,'USub':operator.neg,'UAdd':operator.pos,
       'Not':operator.not_,'Eq':operator.eq,'NotEq':operator.ne,'Lt':operator.lt,
       'LtE':operator.le,'Gt':operator.gt,'GtE':operator.ge,'Is':operator.is_,
       'IsNot':operator.is_not,'In':lambda a,b:a in b,'NotIn':lambda a,b:a not in b,
       'get':operator.getitem,'len':len,'str':str,'int':int,'float':float,
       'lookup':lambda value,key,default=None:dict.get(value,key,default),
       'append':lambda items,value:operator.add(items,[value]),'identity':lambda x:x,'return':lambda x:x}
DONE = {'SUCCEEDED','SKIPPED'}
STOP = {'FAILED','UNKNOWN','CANCELLED','BLOCKED'}


class TaskGraph:
    def __init__(self, graph, revision=1):
        self.graph = graph
        self.revision = revision
        self.state_revision = 0
        self.nodes = graph['nodes']
        self.dependencies = {k:set(n['dependencies']) for k,n in self.nodes.items()}
        for deps in self.dependencies.values():
            if deps-self.nodes.keys():
                raise AgenticError('dependency','Graph references missing nodes')
        self.topology = tuple(TopologicalSorter(self.dependencies).static_order())
        self.dependents = {k:set() for k in self.nodes}
        for key,deps in self.dependencies.items():
            for dep in deps:
                self.dependents[dep].add(key)
        self.states = dict.fromkeys(self.nodes,'PENDING')
        self.cache = {}
        self.ready_inputs = {}
        self.errors = {}
        self.evidence_wait = {}
        self.effect_barriers = {}
        self.operations = {}
        self.rebuild()

    def rebuild(self):
        self.waiting = {k:{d for d in deps if self.states[d] not in DONE}
                        for k,deps in self.dependencies.items()}
        self.ready = set()
        for k in self.topology:
            if self.states[k] in {'PENDING','READY'} and not self.waiting[k]:
                self.activate(k)

    def activate(self,key):
        node=self.nodes[key]
        self.states[key]='READY'
        self.ready.add(key)
        self.ready_inputs[key]=[self.cache.get(k) for k in node['inputs']]

    def finish(self,key,state,value=None):
        self.ready.discard(key)
        self.states[key]=state
        self.state_revision+=1
        if state == 'SUCCEEDED':
            self.cache[key]=value
        if state in DONE:
            # Adapted from dask.local.finish_task. Each predecessor is released once.
            for dep in self.dependents[key]:
                waiting=self.waiting[dep]
                waiting.discard(key)
                if not waiting and self.states[dep]=='PENDING':
                    self.activate(dep)
        elif state in STOP:
            pending=list(self.dependents[key])
            while pending:
                dep=pending.pop()
                if self.states[dep] in {'PENDING','READY'}:
                    self.states[dep]='BLOCKED'
                    self.ready.discard(dep)
                    pending.extend(self.dependents[dep])

    def snapshot(self):
        return copy.deepcopy(dict(graph_revision=self.revision,state_revision=self.state_revision,
            states=self.states,ready_inputs={k:self.ready_inputs[k] for k in self.ready},
            evidence_wait=self.evidence_wait,effect_barriers=self.effect_barriers,
            output_bindings=self.cache,operation_refs=self.operations,errors=self.errors))

    def restore(self,snapshot,operation_history=None):
        self.states.update(snapshot['states'])
        self.cache.update(snapshot['output_bindings'])
        self.errors.update(snapshot['errors'])
        self.evidence_wait.update(snapshot.get('evidence_wait',{}))
        self.effect_barriers.update(snapshot.get('effect_barriers',{}))
        self.operations.update(snapshot['operation_refs'])
        self.state_revision=snapshot['state_revision']
        for key,state in self.states.copy().items():
            if state!='RUNNING':
                continue
            if operation_history is None:
                self.finish(key,'UNKNOWN')
                continue
            op=next((o for o in reversed(operation_history) if o['owner'].get('node_id')==key
                     and o['owner'].get('graph_revision')==self.revision
                     and o['capability']==self.nodes[key].get('capability_id')),None)
            if op is None:
                self.states[key]='PENDING'
            elif op['state']=='succeeded':
                self.operations[key]=op['id']
                value=op['result']
                self.record_result(key,value)
            else:
                self.operations[key]=op['id']
                unknown=op['kind']=='command' and op['started_at'] and (op.get('error') or {}).get('details',{}).get('command_may_have_been_sent',True)
                self.errors[key]=op.get('error') or {'code':'interrupted','operation_id':op['id']}
                self.finish(key,'UNKNOWN' if unknown else 'FAILED')
        self.rebuild()
        for key,inputs in snapshot.get('ready_inputs',{}).items():
            if key in self.ready and self.nodes[key].get('capability_id')=='evidence.verify':
                self.ready_inputs[key]=copy.deepcopy(inputs)

    def verdict_conditions(self, key, fields):
        """Only data flow from a receipt field into a conditional counts as handling it."""
        used=set()
        guard_inputs={g for n in self.nodes.values() for g,_ in n['guard']}
        for k in self.topology:
            n=self.nodes[k]
            args=n['inputs']
            if n['kind'] in ('get','lookup') and len(args)>=2 and args[0]==key and self.nodes[args[1]].get('value') in fields:
                used.add(k)
            elif n['kind'] in ('Eq','NotEq','Not','Is','IsNot','identity','select') and used.intersection(args):
                used.add(k)
        return guard_inputs.intersection(used)

    def record_result(self,key,value):
        n=self.nodes[key]
        if n.get('capability_id')=='evidence.verify':
            self.record_evidence(key,value)
            return
        contract=(n.get('contract') or {}).get('physical_contract',{})
        if isinstance(value,dict):
            aperture=contract.get('role')=='aperture' and value.get('command_completed')
            failed={field for field in ('target_reached','effect_verified') if value.get(field) is False}
            retreat=(n.get('capability_id')=='robot.move_tip' and contract.get('device')=='ladder'
                     and contract.get('role')=='cartesian' and value.get('command_completed')
                     and value.get('plate_retreat_of'))
            if aperture or retreat:
                failed.discard('target_reached')
            if value.get('target_reached') is True and contract.get('role')=='cartesian':
                self.effect_barriers={k:b for k,b in self.effect_barriers.items() if b['kind']!='pose'}
            elif retreat:
                # A missed carry was handled by opening at the measured pose.
                # Retire only its handled arrival guard, never an evidence failure.
                active={g for g,_ in n['guard']}
                for prior,b in list(self.effect_barriers.items()):
                    if (b['kind']=='pose' and b['fields']==['target_reached']
                            and self.nodes[prior].get('capability_id')=='robot.move_tip'
                            and active.intersection(self.verdict_conditions(prior,b['fields']))):
                        del self.effect_barriers[prior]
            if failed and self.verdict_conditions(key,failed):
                self.effect_barriers[key]=dict(kind='pose',fields=sorted(failed))
            elif failed:
                self.errors[key]=dict(code='effect_unconfirmed',result=value,operation_id=self.operations.get(key))
                self.finish(key,'FAILED')
                return
        self.finish(key,'SUCCEEDED',value)

    def record_evidence(self,key,value):
        status=value.get('status') if isinstance(value,dict) else None
        if status not in ('PASS','FAIL','UNKNOWN'):
            # Reconcile older checkpoints only when they contain an explicit verdict.
            status={'yes':'PASS','no':'FAIL'}.get(value.get('verdict') if isinstance(value,dict) else None,'UNKNOWN')
            if status=='UNKNOWN':
                value=dict(status='UNKNOWN',reason='missing_verification_verdict',receipt=value)
        fields={'status','verified','verdict'}
        if value.get('effect')=='payload_held' and value.get('object_id'):
            signature=('payload_held',value['object_id'],None)
        else:
            signature=(value.get('effect'),value.get('target'),value.get('goal'))
        if status=='PASS':
            self.effect_barriers={k:b for k,b in self.effect_barriers.items()
                                  if b.get('kind')!='evidence' or tuple(b.get('predicate',()))!=signature}
        if self.verdict_conditions(key,fields):
            if status!='PASS':
                self.effect_barriers[key]=dict(kind='evidence',fields=sorted(fields),predicate=signature)
            self.finish(key,'SUCCEEDED',value)
        elif status=='UNKNOWN':
            self.evidence_wait[key]=dict(result=value,inputs=self.ready_inputs.get(key,[self.cache.get(i) for i in self.nodes[key]['inputs']]))
            self.finish(key,'WAITING_EVIDENCE')
        elif status=='FAIL':
            self.errors[key]=dict(code='effect_failed',result=value,operation_id=self.operations.get(key))
            self.finish(key,'FAILED')
        else:
            self.finish(key,'SUCCEEDED',value)

    def retry_evidence(self,key,inputs):
        if self.states.get(key)!='WAITING_EVIDENCE' or self.nodes[key].get('capability_id')!='evidence.verify':
            raise AgenticError('graph_state','Only a suspended verifier may be resumed')
        self.evidence_wait.pop(key)
        self.activate(key)
        self.ready_inputs[key]=inputs
        self.state_revision+=1

    def revise(self,graph,base_revision,base_state,invalid=(),preserve=None):
        if (base_revision,base_state)!=(self.revision,self.state_revision):
            raise AgenticError('conflict','Graph advanced during planning')
        if 'UNKNOWN' in self.states.values():
            raise AgenticError('uncertain','Reconcile unknown physical results before revising')
        new=TaskGraph(graph,self.revision+1)
        import hashlib
        from collections import defaultdict

        def signatures(g):
            hashes={}
            for k in g.topology:
                node=g.nodes[k]
                payload={f:v for f,v in node.items() if f not in ('node_id','source_location','dependencies','guard','inputs','timeout_binding','input_bindings','output_bindings')}
                payload.update(inputs=[hashes[d] for d in node['inputs']],
                               dependencies=sorted(hashes[d] for d in g.dependencies[k]),
                               guard=[(hashes[d],flag) for d,flag in node['guard']],
                               timeout=hashes.get(node.get('timeout_binding')))
                hashes[k]=hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
            return hashes

        old_hash=signatures(self)
        new_hash=signatures(new)
        candidates=defaultdict(list)
        for k in self.topology:candidates[old_hash[k]].append(k)
        consumed=set()
        retained={}
        invalid=set(invalid)
        preserve={} if preserve is None else preserve
        if not isinstance(preserve,dict) or not set(preserve)<=new.nodes.keys() or not set(preserve.values())<=self.nodes.keys():
            raise AgenticError('graph_revision','preserve maps new node IDs to existing node IDs')
        for k in new.topology:
            options=[v for v in candidates[new_hash[k]] if v not in invalid|consumed]
            prior=k if k in options else options[0] if len(options)==1 else None
            if k in preserve:
                requested=preserve[k]
                if requested not in options:
                    raise AgenticError('graph_revision','Requested reuse changes node semantics or is invalidated')
                prior=requested
            if prior is None or self.states[prior] not in DONE|{'READY','RUNNING'}:continue
            if self.states[prior]=='RUNNING' and prior!=k:continue
            if not new.dependencies[k]<=retained.keys():continue
            if {retained[d] for d in new.dependencies[k]}!=self.dependencies[prior]:continue
            retained[k]=prior
            consumed.add(prior)
            new.states[k]=self.states[prior]
            if prior in self.cache:new.cache[k]=self.cache[prior]
            if prior in self.operations:new.operations[k]=self.operations[prior]
        if set(preserve)-retained.keys():
            raise AgenticError('graph_revision','Explicitly preserved node has invalid prerequisites')
        if any(s=='RUNNING' and k not in consumed for k,s in self.states.items()):
            raise AgenticError('conflict','Cannot remove or alter an in-flight node')
        new.rebuild()
        new.ready_inputs.update({k:self.ready_inputs[v] for k,v in retained.items()
                                 if v in self.ready_inputs and self.states[v] in ('READY','RUNNING')})
        new.effect_barriers={k:copy.deepcopy(self.effect_barriers[v]) for k,v in retained.items()
                             if v in self.effect_barriers}
        new.retained_from=retained
        return new,sorted(retained)

    async def run(self,dispatch,checkpoint):
        jobs={}
        async def execute(key):
            n=self.nodes[key]
            if any(g not in self.cache or bool(self.cache[g])!=flag for g,flag in n['guard']):
                return 'SKIPPED',None
            args=self.ready_inputs[key]
            kind=n['kind']
            if kind=='call':
                contract=n.get('contract') or {}
                if contract.get('motion') or contract.get('effect')=='motion' or contract.get('physical_contract'):
                    active={g for g,_ in n['guard']}
                    for receipt,barrier in self.effect_barriers.items():
                        if not active.intersection(self.verdict_conditions(receipt,barrier['fields'])):
                            raise AgenticError('effect_precondition','Physical node is outside the explicit recovery branch',
                                               {'receipt':receipt,'command_may_have_been_sent':False})
                return 'SUCCEEDED',await dispatch(key,n,dict(zip(n['names'],args)))
            if kind=='select':
                value=args[1] if args[0] else args[2]
            elif kind=='any':
                value=any(args)
            elif kind=='operation_id':
                value=self.operations[n['inputs'][0]]
            elif kind=='const':
                value=n['value']
            elif kind=='dict':
                value=dict(zip(args[::2],args[1::2]))
            elif kind=='list':
                value=list(args)
            elif kind=='set':
                value=copy.copy(args[0])
                value[args[1]]=args[2]
            else:
                value=OPS[kind](*args)
            if len(json.dumps(value,ensure_ascii=False))>1024*1024:
                raise AgenticError('result_size','Local graph value exceeds limit')
            return 'SUCCEEDED',value
        try:
            while self.ready or jobs:
                if not self.evidence_wait and not any(state in STOP for state in self.states.values()):
                    for key in sorted(self.ready):
                        self.ready.remove(key)
                        self.states[key]='RUNNING'
                        self.state_revision+=1
                        jobs[asyncio.create_task(execute(key))]=key
                    checkpoint(self)
                if not jobs:
                    break
                completed,_=await asyncio.wait(jobs,return_when=asyncio.FIRST_COMPLETED)
                for job in completed:
                    key=jobs.pop(job)
                    try:
                        state,value=job.result()
                    except Exception as exc:
                        err=exc.to_dict() if isinstance(exc,AgenticError) else dict(code='graph',message=str(exc))
                        self.errors[key]=err
                        state='UNKNOWN' if (err.get('details') or {}).get('command_may_have_been_sent') else 'FAILED'
                        value=None
                    if state=='SUCCEEDED' and self.nodes[key]['kind']=='call':
                        self.record_result(key,value)
                    else:
                        self.finish(key,state,value)
                checkpoint(self)
        finally:
            for job in jobs:
                job.cancel()
            if jobs:
                await asyncio.gather(*jobs,return_exceptions=True)
                for key in jobs.values():
                    self.finish(key,'UNKNOWN' if self.nodes[key]['kind']=='call' else 'CANCELLED')
                checkpoint(self)
        return next((self.cache[k] for k in self.graph['returns'] if self.states[k]=='SUCCEEDED'),None)


"""Episode-scoped public sensor state. One writer on the Kernel event loop."""
import asyncio
import hashlib
from dataclasses import asdict, dataclass
import math
import json
import time
from functools import partial
from pathlib import Path
from uuid import UUID, uuid4, uuid5

from agentic.kernel.catalog import Capability
from agentic.kernel.identity import identity
from agentic.kernel.requests import ResourceClaim
from agentic.kernel.services.physical_evidence import PerceptionWorker, measured_attempt
from agentic.sdk.contracts import TOKEN, obj
from agentic.sdk.errors import AgenticError
from agentic.sdk.schema import validate


@dataclass(frozen=True)
class Observation:
    handle: str
    episode: str
    artifact: str
    instance: str
    producer_object: str
    producer_operation: str
    source: str
    step: int
    name: str
    frame: str
    mask: str
    cloud: str
    metadata_digest: str
    owner_acb: str | None
    session_id: str | None


@dataclass(frozen=True)
class WorldEvent:
    event_id: str
    event_type: str
    episode_id: str | None
    device_instance: str
    world_version: int
    observed_step: int
    observed_at: float
    operation_id: str | None
    owner: str | None
    resource_refs: tuple
    changes: dict


class _Subscription:
    """Only small metadata is queued. Every transition is delivered in commit order."""
    def __init__(self, owner, topics, filters):
        self.id = uuid4().hex
        self.owner = dict(owner)
        self.topics = frozenset(topics)
        self.filters = dict(filters or {})
        self.queue = asyncio.Queue()

    def __aiter__(self):
        return self

    async def __anext__(self):
        item = await self.queue.get()
        if item is None:
            raise StopAsyncIteration
        return item


class WorldState:
    def __init__(self,kernel,backend):
        self.kernel=kernel
        self.root=kernel.config.root
        self.store=kernel.acbs.store
        self.data=self.root/'var/data/world_state'
        self.worker=PerceptionWorker(str(Path(backend)/'venv/bin/python'),backend,self.root,streaming=True)
        self.consumer=self.pending=self.submitting=None
        self.closing=False
        self.subscriptions={}
        self.reset(None)
        with self.store.transaction() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS world_history(
                episode_id TEXT, control_step INTEGER, state_version INTEGER, entity TEXT,
                object_id TEXT, observation_ref TEXT, state_before TEXT, state_after TEXT,
                related_operation_id TEXT, timestamp REAL)''')
            db.execute('CREATE INDEX IF NOT EXISTS world_lookup ON world_history(episode_id,object_id,state_version)')
        for name,handler,schema in [
            ('world.register',self.register,obj({'artifact_id':TOKEN,'categories':{'type':'array',
                'items':{'type':'string','minLength':1,'maxLength':128},'minItems':1}},('artifact_id','categories'))),
            ('world.read',self.read,obj({'artifact_id':TOKEN,'object_id':TOKEN,'instance_id':TOKEN,'at_artifact_id':TOKEN,'history':{'type':'boolean'}},('artifact_id',)))]:
            kernel.catalog.register(Capability(name,handler.__doc__,(),handler,partial(validate,schema=schema),
                queue='disembodied',kind='query',metadata={'input_schema':schema}))
        kernel.catalog.register(Capability('perception.stream','Kernel-only incremental scene observation.',
            (ResourceClaim('compute.gpu.local','capacity'),),self.infer,self.internal,
            queue='perception',kind='query',metadata={'timeout_s':120}))

    def subscribe(self, owner, topics, filters=None):
        # Kernel-only. No new public SDK operation or caller-chosen principal.
        if not owner.get('agent_epoch'):
            raise AgenticError('unauthorized','ACB lease required')
        self.kernel.acbs.check_owner(owner)
        row=self.store.read(owner['acb_id'])
        if owner['session_id']!=row['conversation_id']:
            raise AgenticError('unauthorized','Different session')
        sub=_Subscription(owner, topics, filters)
        self.subscriptions[sub.id]=sub
        return sub

    def unsubscribe(self, key):
        sub=self.subscriptions.pop(key,None)
        if sub:sub.queue.put_nowait(None)

    def publish(self,event):
        if event.episode_id!=self.episode:return
        for sub in tuple(self.subscriptions.values()):
            acb=sub.owner['acb_id']
            if event.event_type not in sub.topics:continue
            if event.owner is not None and event.owner!=acb:continue
            if event.owner is None and acb not in self._scene_readers:continue
            if any(getattr(event,k,event.changes.get(k))!=v for k,v in sub.filters.items()):continue
            sub.queue.put_nowait(event)

    def emit(self, topic, *, owner=None, operation=None, step=None, refs=(), **changes):
        if topic=='verification.failed':
            # Only the daemon's accepted, journalled failure for this still-closed
            # grip can veto the next segment. A late reply cannot affect a new grip.
            event=changes['verification']
            gid=event['grip_operation_id']
            if (event['status']=='FAIL' and event['episode_id']==self.episode
                    and event['owner_acb_id']==owner and self._grip_fence.get(owner)==gid
                    and self.kernel.effects.grip_operation(owner,'ladder')==gid):
                for key,rel in self.relations.items():
                    if (rel.get('grip_operation_id')==gid and rel.get('owner_acb')==owner
                            and rel.get('episode_id')==self.episode and rel['status']!='FAIL'):
                        lost=dict(rel,payload=None,status='FAIL',monitor_status='LOST',reason=event['failure_type'],
                                  observed_step=event['observed_step'],evidence_refs=list(refs),
                                  separation_confirmed=event.get('source')=='physical_rule')
                        self.commit(self.latest_device_step,[('relation',key,lost)],operation)
                        break
        if not self.subscriptions:return
        step=self.latest_device_step if step is None else step
        frame=self.frames.get(step,{})
        self.publish(WorldEvent(uuid4().hex,topic,self.episode,
            self.kernel.effects.device_instance('ladder'),self.version,step,
            frame.get('timestamp',time.time()),operation,owner,tuple(refs),changes))

    def _notify_commit(self, step, changes, operation):
        frame=self.frames[step]
        motion=frame.get('operation_id')
        actor=self._motion_owners.get(motion)
        for kind,key,value in changes:
            if kind=='robot':
                self.emit('device.state.updated',owner=actor,operation=motion,step=step,
                    refs=(frame['artifact_id'],),**{k:frame.get(k) for k in
                    ('tcp_position_m','tcp_orientation_xyzw','gripper_opening','camera_id')})
                self.emit('observation.frame.ready',owner=actor,operation=motion,step=step,
                          refs=(frame['artifact_id'],),camera_id=frame.get('camera_id'))
            elif kind=='object':
                handle=value.get('resource_handle') if value.get('visible') else None
                record=self.resources.get(handle)
                linked=(value.get('track_id') is not None and self.session_id is not None
                    and value.get('session_id')==self.session_id and
                    self.registry.get((self.episode,self.session_id,value['track_id']))==key)
                owner=record.owner_acb if record and record.owner_acb else actor
                self.emit('object.observation.updated',owner=owner,operation=operation,step=step,
                    refs=(frame['artifact_id'],handle) if handle else (frame['artifact_id'],),
                    object_id=self.canonical(key),track_valid=linked,
                    **{k:value.get(k) for k in ('visible','status','track_id','session_id','last_seen_step')})
            elif kind=='relation' and value.get('monitor_status'):
                self.emit('retention.updated',owner=value['owner_acb'],operation=operation,step=step,
                    grip=value['grip_operation_id'],target=value['subject'],artifact=frame['artifact_id'],
                    status=value['monitor_status'],reason=value.get('reason'))
            elif kind=='error':
                self.emit('perception.unavailable',step=step,reason=value.get('reason'))

    def operation_notice(self, op):
        """Called after the native ledger and any SWS writes, never from a model callback."""
        if not self.subscriptions:return
        running=op.state=='running'
        if not running and not op.finished_at:return
        acb=op.task_id
        name=op.capability
        meta=dict(owner=acb,operation=op.id)
        result=op.result if isinstance(op.result,dict) else {}
        if op.kind=='command' and running:
            self._motion_owners[op.id]=acb
        if name=='robot.snapshot' and op.state=='succeeded' and any(
                f['artifact_id']==result.get('artifact_id') for f in self.frames.values()):
            self._scene_readers.add(acb)
        info={k:result[k] for k in ('command_completed','target_reached','position_m',
            'target_position_m','orientation_xyzw','target_opening','steps_used','reused','opening','stable') if k in result}
        if running and name=='robot.set_gripper':
            with self.store.connection() as db:
                row=db.execute('SELECT body FROM native_inputs WHERE id=?',(op.id,)).fetchone()
            if row:
                info['target_opening']=json.loads(row[0]).get('opening')
                if info['target_opening'] in (0,1):
                    # Invalidate the old attempt before readers can accept a late model result.
                    self._grip_fence[acb]=op.id
        self.emit('operation.started' if running else 'operation.completed',**meta,
                  capability=name,state=op.state,receipt=info,epoch=op.owner.get('agent_epoch'),
                  revision=op.owner.get('graph_revision'))
        if name=='grasp.plan' and op.id in self.bindings and op.state=='succeeded':
            self._scene_readers.add(acb)
            self.emit('grasp.planned',**meta,refs=(self.bindings[op.id]['handle'],))
        if name!='robot.set_gripper':return
        if running:
            if info.get('target_opening')==1:
                self.emit('gripper.release.started',**meta)
        elif op.state=='succeeded' and not info.get('reused') and info.get('command_completed'):
            self._grip_fence[acb]=op.id
            if info.get('target_opening')==0:
                self.emit('gripper.closed',**meta,receipt=info,binding=dict(self.bindings.get(op.id,{})))
            elif info.get('target_opening')==1 and info.get('target_reached'):
                self.emit('gripper.released',**meta,receipt=info)

    def frame_available(self,frame):
        """Validate sensor provenance without reading or copying the image payload."""
        root=(self.root/'var/data/photos').resolve()
        directory=root/frame['artifact_id']
        try:
            meta=directory/'metadata.json'
            if directory.parent!=root or meta.resolve()!=meta:return False
            header=json.loads(meta.read_bytes())
            image=directory/'frame.jpg'
            return (header['artifact_id']==frame['artifact_id'] and header['step']==frame['step']
                    and header['image_available'] is True and header['frame_id']==frame['camera_id']
                    and Path(header['image_path']).resolve()==image and image.resolve()==image
                    and image.is_file() and image.stat().st_size>0)
        except (ValueError,KeyError,OSError,TypeError):
            return False

    def verification_images(self,owner,ids):
        """Authorize per-step sensor frames without minting synthetic snapshot operations."""
        acb=owner['acb_id']
        if (not self.episode or self._ended or owner.get('episode_id')!=self.episode
                or self._grip_fence.get(acb)!=owner.get('grip_operation_id')
                or not owner.get('grip_operation_id')):return False
        grip=owner['grip_operation_id']
        binding=self.bindings.get(grip,{})
        if (binding.get('owner_acb')!=acb or binding.get('grip_operation')!=grip
                or not binding.get('contact_operation') or not 1<=len(ids)<=4):return False
        # A different attempt under this same lease must not supply historical images.
        contacts=[s for s,f in self.frames.items() if f.get('operation_id')==binding['contact_operation']]
        closes=[s for s,f in self.frames.items() if f.get('operation_id')==grip]
        if not contacts or not closes or max(contacts)+1!=min(closes):return False
        before,closed=min(contacts)-1,max(closes)
        frames={v['artifact_id']:v for v in self.frames.values() if v['artifact_id'] in ids}
        if set(frames)!=ids or not any(f['step']>closed for f in frames.values()):return False
        if any((f['step']!=before and f['step']<closed) or
               f['camera_id']!=self.frames[closed]['camera_id'] for f in frames.values()):return False
        with self.store.connection() as db:
            for item in frames.values():
                op=item['operation_id']
                if (self._motion_owners.get(op)!=acb or item['episode_id']!=self.episode
                        or not self.frame_available(item)):return False
                row=db.execute('SELECT body FROM native_operations WHERE id=? AND acb=?',(op,acb)).fetchone()
                if not row:return False
                data=json.loads(row[0])
                if (data['kind']!='command' or not data.get('started_at') or
                    data['owner'].get('attempt_id')!=owner['attempt_id'] or
                    data['owner'].get('agent_epoch')!=owner['agent_epoch']):return False
        return True

    def reset(self,episode):
        if getattr(self,'episode',None) and not self._ended:
            self.emit('episode.ended',reason='scene_reset')
        if hasattr(self,'_committed'):self._committed.set()
        self._committed=asyncio.Event()
        self._evidence_steps={0}
        self._latest_stream=None
        self._protected_ops=set()
        self._demands={}
        self._replacements={}
        self._inflight=None
        self._motion_owners,self._grip_fence,self._scene_readers={},{},set()
        self._ended=False
        self.episode=episode
        self.latest_device_step=self.latest_perception_step=-1
        self.session_id=self.error=None
        self.version=0
        self.categories=[]
        self.anchor=None
        self.object_aliases={}
        self.resources,self.resource_index,self.bindings={},{},{}
        self.referenced=set()
        self.inspection_views=set()
        self.failed_plans={}
        self.plan_locks={}
        self.objects,self.registry,self.robot,self.relations,self.frames={},{},{},{},{}
        if episode:
            with self.store.connection() as db:
                stored=db.execute('SELECT MAX(state_version) FROM world_history WHERE episode_id=?',(episode,)).fetchone()[0]
            if stored:
                self.version=stored
                self.error='tracking_continuity_lost'
                self._restore(episode)

    def _instance_data(self,artifact,instance):
        """Dereference only native, immutable geometry under the Artifact Store."""
        if any(not isinstance(v,str) or not v or v in ('.','..') or '/' in v or '\\' in v
               for v in (artifact,instance)):
            raise ValueError('invalid_resource_reference')
        root=(self.root/'var/data/photos').resolve()
        folder=root/artifact/('instance-'+instance)
        meta=folder/'instance.json'
        if meta.resolve()!=meta:raise ValueError('foreign_instance')
        raw=meta.read_bytes()
        info=json.loads(raw)
        if (not isinstance(info,dict) or info.get('observation_id')!=artifact or info.get('instance_id')!=instance
                or info.get('status')!='PASS' or info.get('frame_id')!='base' or not info.get('object_id')
                or self.frames.get(info.get('step'),{}).get('artifact_id')!=artifact):
            raise ValueError('source_instance_mismatch')
        for field,name in [('mask_ref','mask.png'),('point_cloud_ref','points.npy')]:
            path=folder/name
            if info.get(field)!=path.relative_to(root).as_posix() or path.resolve()!=path or not path.is_file():
                raise ValueError('invalid_geometry_reference')
        return info,hashlib.sha256(raw).hexdigest()

    def _publish(self,info,op,source,changes,session=None):
        """Stage the exact producer identity, never an alias or merged mask."""
        artifact,instance=info['observation_id'],info['instance_id']
        data,digest=self._instance_data(artifact,instance)
        if any(data[k]!=info.get(k) for k in ('object_id','step','frame_id','status','mask_ref','point_cloud_ref')):
            raise ValueError('source_instance_mismatch')
        owner=None if session else op.task_id
        if not op.id or (not session and not self._owns_frame(owner,artifact)):
            raise ValueError('foreign_observation')
        handle='sws:'+hashlib.sha256(json.dumps([self.episode,artifact,instance],separators=(',',':')).encode()).hexdigest()
        record=Observation(handle,self.episode,artifact,instance,data['object_id'],op.id,source,
                           data['step'],data['name'],data['frame_id'],data['mask_ref'],data['point_cloud_ref'],
                           digest,owner,session)
        existing=self.resources.get(handle)
        if existing:
            # A locate can return an already published stream instance. Keep the first producer.
            if existing.metadata_digest!=digest or (session and session!=existing.session_id):
                raise ValueError('conflicting_publication')
        else:
            changes.append(('resource',handle,asdict(record)))
        return handle

    def _owns_frame(self,owner,artifact):
        with self.store.connection() as db:
            return bool(db.execute('SELECT 1 FROM native_artifacts WHERE acb=? AND id=?',
                                   (owner,artifact)).fetchone())

    def resource(self,handle,owner):
        record=self.resources.get(handle)
        if (not record or record.episode!=self.episode or record.owner_acb not in (None,owner)
                or (record.session_id and record.session_id!=self.session_id)
                or not self._owns_frame(owner,record.artifact)):
            raise ValueError('unauthorized_resource')
        info,digest=self._instance_data(record.artifact,record.instance)
        if digest!=record.metadata_digest or info['object_id']!=record.producer_object:
            raise ValueError('immutable_metadata_changed')
        return record,info

    def _bind(self,op,attempt,changes):
        """Bind the exact plan input, then inherit it through the unique measured contact."""
        if attempt:
            plan=self.bindings.get(attempt['plan_operation'])
            if not plan or plan['owner_acb']!=op.task_id:
                raise ValueError('missing_plan_binding')
            record,_=self.resource(plan['handle'],op.task_id)
            if (attempt['before'],attempt['object_id'],attempt['point_cloud_ref'],attempt['instance_id'])!=(
                    record.artifact,record.producer_object,record.cloud,record.instance):
                raise ValueError('grasp_binding_mismatch')
            binding=dict(plan,grip_operation=op.id,contact_operation=attempt['motion_operation'],
                         candidate=attempt['candidate'])
        else:
            p=op.result
            handle=self.resource_index.get((p['observation_id'],p['instance_id']))
            record,_=self.resource(handle,op.task_id)
            if p['object_id']!=record.producer_object or p['point_cloud_ref']!=record.cloud:
                raise ValueError('plan_binding_mismatch')
            binding=dict(handle=handle,owner_acb=op.task_id,plan_operation=op.id,
                         producer_operation=record.producer_operation)
        previous=self.bindings.get(op.id)
        if previous and previous!=binding:raise ValueError('immutable_binding_conflict')
        if not previous:changes.append(('binding',op.id,binding))
        return binding

    def grasp_source(self,owner,attempt):
        binding=self.bindings.get(attempt['close_operation'])
        if (not binding or binding['owner_acb']!=owner or binding['plan_operation']!=attempt['plan_operation']
                or binding['candidate']!=attempt['candidate'] or binding['contact_operation']!=attempt['motion_operation']):
            raise ValueError('missing_or_conflicting_binding')
        record,info=self.resource(binding['handle'],owner)
        if (record.artifact,record.producer_object,record.cloud,record.instance)!=(
                attempt['before'],attempt['object_id'],attempt['point_cloud_ref'],attempt['instance_id']):
            raise ValueError('grasp_binding_mismatch')
        return record,info

    def _restore(self,episode):
        # Restore provenance and history only. Never resume live tracking from stale frames.
        with self.store.connection() as db:
            rows=db.execute("SELECT entity,state_after,related_operation_id FROM world_history "
                "WHERE episode_id=? AND entity IN ('robot','stream','object','resource','binding') "
                "ORDER BY state_version,rowid",(episode,))
            for kind,body,op in rows:
                value=json.loads(body)
                if kind=='robot':
                    self.frames[value['step']]=self.robot=value
                    self.latest_device_step=value['step']
                elif kind=='stream':
                    self._latest_stream=dict(step=value['step'],captured_at=self.frames[value['step']]['timestamp'],
                                             finished_at=value.get('finished_at'),committed_at=None)
                    self.session_id=value['session_id']
                    self.latest_perception_step=value['step']
                elif kind=='object':
                    oid=value['object_id']
                    self.objects[oid]=value
                    if value.get('track_id') is not None:
                        self.registry[episode,value['session_id'],value['track_id']]=oid
                    assoc=value.get('association')
                    if assoc:
                        for key in self._members(assoc['alias_id'])+[assoc['alias_id']]:
                            self.object_aliases[key]=self.canonical(assoc['canonical_id'])
                elif kind=='resource':
                    record=Observation(**value)
                    if record.episode==episode and record.producer_operation==op:
                        self.resources[record.handle]=record
                        self.resource_index[record.artifact,record.instance]=record.handle
                elif kind=='binding' and value['handle'] in self.resources:
                    self.bindings[op]=value

    def internal(self,params):
        if params is not self.submitting:
            raise AgenticError('unauthorized','Only the observation consumer can advance the session')
        return params

    def _next_frame(self):
        """A single causal stream. Jump over ordinary frames only, never an evidence barrier."""
        first=self.latest_perception_step+1
        if first>self.latest_device_step:return None
        required=self._evidence_steps | self._demands.keys()
        barrier=min((i for i in required if i>=first),default=self.latest_device_step)
        return min(barrier,self.latest_device_step)

    def demand(self,step,reason):
        """Pin one actual device exposure for all callers. One stream request per exposure."""
        if self.latest_perception_step<step<=self.latest_device_step:
            self._demands.setdefault(step,set()).add(reason)

    async def require_current(self,row,reason):
        """Wait before obtaining any GPU claim. Only the same device exposure can satisfy this request."""
        self.refresh()
        if not self.episode or not self.categories:return
        episode=self.episode
        step=self.latest_device_step
        if step<0:return
        frame=self.frames[step]
        start=time.time()
        limit=float(self.kernel.config.kernel.get('perception_wait_s',40.))
        deadline=min(row['deadline'],start+limit)
        book=row.get('grasp_recovery') or {}
        if book.get('active'):
            from agentic.kernel.services.physical_evidence import recovery_remaining
            deadline=min(deadline,start+recovery_remaining(book))
        if self.latest_perception_step<step:
            self.demand(step,reason)
            with self.store.transaction() as db:
                self.store.event(db,row['acb_id'],'sws.request',dict(step=step,capability=reason,
                    artifact=frame['artifact_id'],captured_at=frame['timestamp'],requested_at=start))
        while self.latest_perception_step<step:
            if self.error or self.closing or self._ended or episode!=self.episode:break
            if self.latest_device_step!=step:break
            signal=self._committed
            try:
                await asyncio.wait_for(signal.wait(),max(0.,deadline-time.time()))
            except asyncio.TimeoutError:
                raise AgenticError('perception_blocked','perception_timeout',dict(step=step,capability=reason))
        if self.error or self.closing or self._ended or episode!=self.episode:
            raise AgenticError('perception_blocked',self.error or 'scene_unavailable')
        if (step!=self.latest_device_step or step!=self.latest_perception_step or
                frame['artifact_id']!=self.robot.get('artifact_id')):
            raise AgenticError('scene_changed_since_observation','Device advanced while waiting')
        if time.time()>=deadline:raise AgenticError('perception_blocked','perception_timeout')
        with self.store.transaction() as db:
            self.store.event(db,row['acb_id'],'sws.consumed',dict(step=step,capability=reason,
                artifact=frame['artifact_id'],captured_at=frame['timestamp'],requested_at=start,
                age_s=time.time()-frame['timestamp'],wait_s=time.time()-start))
        return frame

    def _wake_readers(self):
        self._committed.set()
        self._committed=asyncio.Event()

    async def infer(self,**params):
        # The GPU may have been busy after submit. Coalesce again immediately before inference.
        self.refresh()
        if params['episode_id']!=self.episode:
            raise AgenticError('stale_observation','Scene reset before inference')
        step=self._next_frame()
        if step is None:raise AgenticError('stale_observation','Already committed')
        last=self.latest_perception_step
        self._inflight=(self.episode,step,last)
        params.update(step=step,previous_step=last,artifact_id=self.frames[step]['artifact_id'])
        return await self.worker.request(self.root/'var/data/photos',params)

    def commit(self,step,changes,operation=None):
        """Each batch becomes visible as a single version. No await between commit and publication."""
        frame=self.frames[step]
        version=self.version+1
        rows=[]
        for kind,key,value in changes:
            old=self.robot if kind=='robot' else self.objects.get(key) if kind=='object' else (
                self.relations.get(key) if kind=='relation' else None)
            rows.append((self.episode,step,version,kind,key if kind=='object' else value.get('subject'),
                         frame['artifact_id'],json.dumps(old),json.dumps(value,allow_nan=False),
                         operation or frame['operation_id'],time.time()))
        with self.store.transaction() as db:
            db.executemany('INSERT INTO world_history VALUES(?,?,?,?,?,?,?,?,?,?)',rows)
        for kind,key,value in changes:
            if kind=='resource':
                record=Observation(**value)
                self.resources[key]=record
                self.resource_index[record.artifact,record.instance]=key
            if kind=='binding':self.bindings[key]=value
            if kind=='robot':self.robot=value
            if kind=='object':self.objects[key]=value
            if kind=='relation':self.relations[key]=value
        self.version=version
        sample=next((v for kind,_,v in changes if kind=='stream'),None)
        if sample is not None:
            self._latest_stream=dict(step=step,captured_at=frame['timestamp'],finished_at=sample.get('finished_at'),
                                     committed_at=time.time())
            self.latest_perception_step=step
            self._evidence_steps.difference_update(i for i in tuple(self._evidence_steps) if i<=step)
            self._demands.pop(step,None)
            self._wake_readers()
        if self.subscriptions:self._notify_commit(step,changes,operation)

    def refresh(self):
        index=self.data/'current.json'
        if not index.is_file():return
        current=json.loads(index.read_text())
        episode=current['episode_id']
        if not episode or Path(episode).name!=episode or episode in ('.','..'):
            raise ValueError('Invalid scene')
        if episode!=self.episode:self.reset(episode)
        for step in range(self.latest_device_step+1,current['step']+1):
            frame=json.loads((self.data/episode/'frames'/f'{step:06d}.json').read_text())
            if frame['episode_id']!=episode or frame['step']!=step:
                raise ValueError('Out-of-order device observation')
            # Keep the committed device sample identical to the frame indexed
            # by step. Restore already does this; a copy fails the reset fence.
            frame['active_operation_id']=frame['operation_id']
            self.frames[step]=frame
            if frame.get('operation_id') in self._protected_ops:
                self._evidence_steps.add(step)
            self.commit(step,[('robot',None,frame)])
            self.latest_device_step=step
        if self.subscriptions and not self._ended and (self.data/episode/'ended.json').is_file():
            from agentic.adapters.robot_ladder import episode_end
            if episode_end(self.root):
                self._ended=True
                self._wake_readers()
                self.emit('episode.ended',reason='EpisodeOver')

    def canonical(self,key):
        return self.object_aliases.get(key,key)

    def _members(self,key):
        oid=self.canonical(key)
        return [raw for raw in self.objects if self.canonical(raw)==oid]

    def _current(self,oid):
        members=self._members(oid)
        if not members:return None
        return max((self.objects[k] for k in members),
                   key=lambda s:(s['last_seen_step'],s['visible'],s.get('track_id') is not None))

    def _array(self,frame,ref,mask=False):
        import numpy as np
        folder=(self.root/'var/data/photos'/frame).resolve()
        path=(self.root/'var/data/photos'/ref).resolve()
        if path.parent.parent!=folder or path.name!=('mask.png' if mask else 'points.npy'):
            raise ValueError('Foreign measurement geometry')
        if mask:
            from PIL import Image
            with Image.open(path) as image:return np.asarray(image.convert('L'))!=0
        points=np.load(path,allow_pickle=False)
        if points.ndim!=2 or points.shape[1]!=3 or not len(points) or not np.isfinite(points).all():
            raise ValueError('Invalid instance cloud')
        return points

    def reconcile_measurement(self,artifact_id,measurement,peers=()):
        """Only alias unique, mutual same-exposure matches across the two sources."""
        import numpy as np
        def valid(m):
            i=m.get('instance') or {}
            return (m['visible'] and m['artifact_id']==artifact_id and m['status'] in ('observed','unlinked_observation')
                and i.get('observation_id')==artifact_id and i.get('object_id')==m['object_id']
                and i.get('frame_id')=='base' and i.get('step')==m['last_seen_step'])
        if not valid(measurement):return
        pool=[m for m in (*self.objects.values(),*peers,measurement) if valid(m)]
        arrays={}
        def geom(m):
            i=m['instance']
            k=i['instance_id']
            if k not in arrays:
                arrays[k]=(self._array(artifact_id,i['mask_ref'],True),
                           self._array(artifact_id,i['point_cloud_ref']).mean(axis=0,dtype=float))
            return arrays[k]
        def matches(a):
            candidates={}
            for b in pool:
                if ((a.get('track_id') is None)==(b.get('track_id') is None)
                        or a['category']!=b['category'] or a['object_id']==b['object_id']):continue
                ma,ca=geom(a)
                mb,cb=geom(b)
                if ma.shape!=mb.shape:continue
                distance=float(np.linalg.norm(ca-cb))
                iou=float(np.count_nonzero(ma & mb)/max(1,np.count_nonzero(ma | mb)))
                if iou>=.90 and distance<=.010:candidates[b['object_id']]=(b,iou,distance)
            return candidates
        try:
            possible=matches(measurement)
            if len(possible)!=1:return
            other,iou,distance=next(iter(possible.values()))
            if len(matches(other))!=1:return
        except (KeyError,OSError,ValueError):
            return
        new=self.canonical(measurement['object_id'])
        old=self.canonical(other['object_id'])
        if new==old:return
        # Never collapse independent video tracks, including temporarily hidden ones.
        tracked={self.canonical(v) for v in self.registry.values()}
        if new in tracked and old in tracked:return
        pinned=self.referenced | {k[0] for k in self.relations}
        if new in pinned and old in pinned:return
        if new in pinned or (new in self.objects and old not in pinned):
            new,old=old,new
        for key in self._members(new)+[new]:
            self.object_aliases[key]=old
        measurement.update(association=dict(canonical_id=old,alias_id=new,other_instance=other['instance']['instance_id'],
                                            iou=iou,center_distance_m=distance))

    def retention(self,owner,grip):
        return next((r for r in self.relations.values() if r.get('episode_id')==self.episode
            and r['predicate']=='held_by' and r.get('owner_acb')==owner
            and r.get('grip_operation_id')==grip and r.get('monitor_status')),None)

    async def finish_grip_checks(self,owner,deadline):
        # Only drain already published CPU evidence. A model is never in this path.
        daemon=getattr(getattr(self.kernel,'acbs',None),'verifiers',{}).get(owner)
        if daemon and daemon.active:
            try:
                await asyncio.wait_for(daemon.measured(),max(0.,deadline-time.time()))
            except asyncio.TimeoutError:
                raise AgenticError('perception_blocked','grip_measurement_timeout',
                                   dict(command_may_have_been_sent=False))

    def grip_assessment(self,owner,grip,subject,handle,artifact):
        rel=self.retention(owner,grip)
        if (not rel or self._grip_fence.get(owner)!=grip or rel['subject']!=subject
                or not handle or rel.get('source_handle')!=handle or self.error
                or artifact!=self.robot.get('artifact_id') or self.latest_device_step!=self.latest_perception_step):
            return 'UNKNOWN','stale_or_unbound_grip'
        if rel['monitor_status']=='LOST':return 'FAIL',rel['reason']
        if not self._carrying(rel) or rel['last_processed_step']!=self.latest_device_step:
            return 'UNKNOWN','no_current_lift_sample'
        try:
            sample=self._payload_input(rel)
        except ValueError:
            return 'UNKNOWN','stale_payload_geometry'
        if sample and not sample.get('projection_only'):
            return 'PASS','measured_co_motion_at_jaws'
        return 'UNKNOWN',rel.get('reason','awaiting_retention_evidence')

    def empty_for_reset(self,owner,grip):
        # Failure of the intended pickup does not imply empty fingers. Only a
        # separated target and sustained closure within measured jitter permit reset.
        rel=self.retention(owner,grip)
        if (not rel or rel['monitor_status']!='LOST' or rel.get('reason')=='wrong_object_grasped'
                or self._grip_fence.get(owner)!=grip or self.latest_device_step!=self.latest_perception_step
                or self.error or self._ended):return False
        step=self.latest_device_step
        if step-3<rel['close_step']:return False
        for k in range(step-3,step+1):
            frame=self.frames.get(k,{})
            value=frame.get('gripper_opening')
            if (frame.get('episode_id')!=self.episode or not isinstance(value,(int,float))
                    or not 0<=value<.005):return False
        return self.robot is self.frames[step] and (
            rel.get('separation_confirmed') or rel.get('reason') in ('payload_lost','grasp_failed'))

    def _begin_hold(self,op,oid,step):
        result=op.result
        grip=result['active_references']['grip_operation_id']
        old=self.retention(op.task_id,grip)
        if old and old['subject']!=oid:return
        if old and old['monitor_status']=='LOST':return
        refs=[op.id,*result.get('source_operation_ids',[])]
        status=result['status']
        relation=dict(subject=oid,predicate='held_by',object='gripper',episode_id=self.episode,
            owner_acb=op.task_id,grip_operation_id=grip,observed_step=step,evidence_refs=refs,
            source_handle=result.get('resource_handle'),
            status=status,last_processed_step=step)
        if status=='FAIL':
            return {**(old or {}),**relation,'payload':None,'monitor_status':'LOST','reason':result['reason']}
        if status!='PASS':
            if old:
                # A semantic UNKNOWN does not invalidate independently measured co-motion.
                return dict(old,status='UNKNOWN',reason=result['reason'],evidence_refs=refs,observed_step=step)
            return relation
        if old and old.get('initial_verification_id'):
            return dict(old,observed_step=step,evidence_refs=refs,last_positive_step=step,
                        status='PASS',monitor_status='CONSISTENT',reason='supplemental_verification')
        frame=self.frames[step]
        instance=self.measurement(oid,frame['artifact_id']) or {}
        attempt=result.get('grasp_attempt') or {}
        empty_checked=None
        if any(c.get('measurements',{}).get('empty_segment_clear') is True for c in result.get('checks',[])):
            from agentic.kernel.services.discovery import observation_segment
            empty_checked=observation_segment(self.kernel.acbs.agent.history(op.task_id),result['grip_context'],grip,world=self)
        if old:
            relation={**old,**relation}
            if not relation['source_handle']:relation['source_handle']=old['source_handle']
        held=dict(relation,initial_verification_id=op.id,anchor_step=step,anchor_artifact_id=frame['artifact_id'],
            anchor_point_cloud_ref=instance.get('point_cloud_ref'),last_positive_step=step,
            monitor_status='CONSISTENT',reason='initial_verification',candidate=relation.get('candidate',attempt.get('candidate')),
            plan_operation=relation.get('plan_operation',attempt.get('plan_operation')),empty_checked=empty_checked)
        if self.latest_perception_step==step and instance:
            peers=[p for p in self.objects.values() if p.get('artifact_id')==frame['artifact_id']]
            primary=[p for p in peers if self.canonical(p['object_id'])==oid]
            if len(primary)==1:
                try:held['payload']=self._payload_geometry(held,frame,peers,primary[0])
                except (ValueError,KeyError,TypeError,OSError) as exc:
                    held['payload_unavailable']=str(exc)
        return held

    @staticmethod
    def gripper_frame(points,robot):
        import numpy as np
        from scipy.spatial.transform import Rotation
        return Rotation.from_quat(robot['tcp_orientation_xyzw']).inv().apply(
            points-np.asarray(robot['tcp_position_m']))

    def _payload_geometry(self,rel,frame,peers,primary,*,allow_projection=False):
        """Per-exposure membership, never an alias. Raw depth can predate a new track."""
        import numpy as np
        from scipy.spatial import cKDTree
        from scipy.spatial.transform import Rotation
        step=frame['step']
        if (not primary.get('visible') or not primary.get('instance') or primary.get('status')!='observed'
                or self.canonical(primary['object_id'])!=rel['subject'] or primary['artifact_id']!=frame['artifact_id']
                or primary['session_id']!=self.session_id
                or not self._carrying(rel) or rel['monitor_status']!='CONSISTENT'
                or self._grip_fence.get(rel['owner_acb'])!=rel['grip_operation_id']
                or frame['episode_id']!=self.episode or not primary.get('resource_handle')):
            return
        resolution=self.kernel.catalog.get('robot.move_tip').metadata['physical_contract']['position_resolution_m']
        points=self._array(frame['artifact_id'],primary['instance']['point_cloud_ref'])
        local=self.gripper_frame(points,frame)
        store=self.root/'var/data/photos'
        with np.load(store/frame['artifact_id']/'rgbd.npz',allow_pickle=False) as data:
            cam=data['base_from_camera']
            pixel=float(np.median((points-cam[:3,3])@cam[:3,2])/min(np.diag(data['intrinsics'])[:2]))
        if not np.isfinite(pixel) or pixel<=0:return
        error=max(resolution,4*pixel)
        # Two separated measured poses. Small increments near the end of a move
        # are not a motion baseline. Never cross a closure, reset or camera change.
        views=[]
        for k in range(step-1,rel['close_step']-1,-1):
            past=self.frames.get(k)
            if not past or past['episode_id']!=self.episode or past['camera_id']!=frame['camera_id']:return
            r=Rotation.from_quat(past['tcp_orientation_xyzw'])
            p=np.asarray(past['tcp_position_m'])
            tcp=r.apply(np.median(local,axis=0))+p
            if np.linalg.norm(tcp-np.median(points,axis=0))<=4*error:continue
            if views and np.linalg.norm(tcp-views[0][3])<=2*error:continue
            with np.load(store/past['artifact_id']/'rgbd.npz',allow_pickle=False) as data:
                views.append((k,r,p,tcp,data['depth_m'],data['intrinsics'],data['base_from_camera']))
            if len(views)==2:break
        if len(views)<2:return

        # A previous unobstructed view of the static location is informative
        # even if the wrist later crosses that ray. Never borrow a previous grip.
        anchor=self.frames[rel.get('anchor_step',rel['close_step'])]
        with np.load(store/anchor['artifact_id']/'rgbd.npz',allow_pickle=False) as data:
            reference=data['depth_m'],data['intrinsics'],data['base_from_camera']

        def rays(expected,depth,intr,tf):
            xyz=(expected-tf[:3,3])@tf[:3,:3]
            z=xyz[:,2]
            uv=np.rint((xyz@intr.T)[:,:2]/np.maximum(z[:,None],1e-9)).astype(int)
            u,v=uv.T
            valid=(z>0)&(u>=0)&(u<depth.shape[1])&(v>=0)&(v<depth.shape[0])
            delta=np.full(len(expected),np.nan)
            delta[valid]=depth[v[valid],u[valid]]-z[valid]
            return delta

        def surface_match(expected,depth,intr,tf):
            # At oblique surfaces a rounded projected pixel can see the background.
            # Query only actual depth samples within the projected metric neighbourhood.
            cam=(expected-tf[:3,3])@tf[:3,:3]
            if np.any(cam[:,2]<=error):return np.zeros(len(cam),bool)
            uv=(cam@intr.T)[:,:2]/cam[:,2:]
            pad=math.ceil(error*max(intr[0,0],intr[1,1])/cam[:,2].min())+1
            x,y=np.maximum(0,np.floor(uv.min(0)).astype(int)-pad)
            right,bottom=np.minimum(depth.shape[::-1],np.ceil(uv.max(0)).astype(int)+pad)
            if x>=right or y>=bottom:return np.zeros(len(cam),bool)
            patch=depth[y:bottom,x:right]
            v,u=np.nonzero((patch>0)&np.isfinite(patch))
            z=patch[v,u]
            samples=np.column_stack(((u+x-intr[0,2])*z/intr[0,0],(v+y-intr[1,2])*z/intr[1,1],z))
            return cKDTree(samples).query(cam,distance_upper_bound=error)[0]<=error

        def ownership(cloud,info):
            body=self.gripper_frame(cloud,frame)
            keep=cloud[:,2]>float(info['support_z_m'])+error
            clear=np.zeros(len(cloud),bool)
            if anchor['step']<step:
                diff=rays(cloud,*reference)
                clear=np.isfinite(diff)&(diff>2*error)
            ambiguous=np.zeros(len(cloud),bool)
            earlier_free=np.zeros(len(cloud),bool)
            for _,r,p,_,depth,intr,tf in views:
                predicted=r.apply(body)+p
                keep &= np.linalg.norm(predicted-cloud,axis=1)>4*error
                static=rays(cloud,depth,intr,tf)
                moving=surface_match(predicted,depth,intr,tf)
                free=np.isfinite(static)&(static>2*error)
                earlier_free |= ambiguous & free
                ambiguous |= abs(static)<=error
                clear |= free
                keep &= moving
            owned=keep & clear & ~ambiguous
            # A thick object can move through its future location. Only
            # recover edges of an already proven primary surface when both
            # displaced views agree, the older view saw free space and the
            # same local surface was also measured at closure.
            edge=keep & earlier_free
            if cloud is points and owned.sum()>=24 and edge.any() and views[-1][0]>rel['close_step']:
                close=self.frames[rel['close_step']]
                if close['episode_id']==self.episode and close['camera_id']==frame['camera_id']:
                    ids=np.flatnonzero(edge)
                    ids=ids[cKDTree(cloud[owned]).query(cloud[ids])[0]<=error]
                    if len(ids):
                        expected=Rotation.from_quat(close['tcp_orientation_xyzw']).apply(body[ids])+close['tcp_position_m']
                        with np.load(store/close['artifact_id']/'rgbd.npz',allow_pickle=False) as data:
                            owned[ids]=surface_match(expected,data['depth_m'],data['intrinsics'],data['base_from_camera'])
            return owned

        def entry(item,mask):
            return dict(instance_id=item['instance']['instance_id'],track_id=item['track_id'],
                        handle=item['resource_handle'],object_id=item['object_id'],
                        count=int(mask.sum()),total=len(mask),selection=np.packbits(mask).tobytes().hex())

        def settled_after_turn():
            # A load can settle into a different orientation during inspection.
            # Use two independent exposures of that orientation and require a
            # full displacement baseline, a clear earlier ray and the same grip.
            if (not rel.get('payload_reoriented') or not rel.get('lift_operation')
                    or (rel.get('last_positive_step') or 0)<=rel['close_step'] or not frame.get('operation_id')
                    or frame['operation_id']==rel['lift_operation'] or frame['gripper_opening']<=.05):return
            candidates=[]
            for k in range(step-1,rel['close_step'],-1):
                past=self.frames.get(k)
                if (not past or past['episode_id']!=self.episode or past['camera_id']!=frame['camera_id']
                        or past['operation_id'] not in (frame['operation_id'],rel['lift_operation'])
                        or past['gripper_opening']<=.05 or abs(past['gripper_opening']-frame['gripper_opening'])>=.08):return
                pos=np.asarray(past['tcp_position_m'])
                if np.linalg.norm(pos-frame['tcp_position_m'])<=2*error:continue
                if candidates and np.linalg.norm(pos-candidates[0][1])<=2*error:continue
                if candidates and np.linalg.norm(pos-frame['tcp_position_m'])<=4*error:continue
                candidates.append((past,pos))
                if len(candidates)==2:break
            if len(candidates)<2 or candidates[-1][0]['operation_id']!=rel['lift_operation']:return
            source=self.resources[rel['source_handle']]
            original=self.frames.get(source.step)
            if (not original or source.episode!=self.episode or source.step>=rel['close_step']
                    or original['camera_id']!=frame['camera_id'] or original['artifact_id']!=source.artifact):return
            with np.load(store/source.artifact/'rgbd.npz',allow_pickle=False) as data:
                static=rays(points,data['depth_m'],data['intrinsics'],data['base_from_camera'])
            valid=np.isfinite(static)&(static>2*error)&(points[:,2]>primary['instance']['support_z_m']+error)
            for (past,pos),minimum in zip(candidates,(2*error,4*error)):
                item=self.measurement(rel['subject'],past['artifact_id'])
                if not item or item['raw_object_id']!=primary['instance']['object_id']:return
                prior=self._array(past['artifact_id'],item['point_cloud_ref'])
                expected=Rotation.from_quat(past['tcp_orientation_xyzw']).apply(local)+pos
                valid &= (np.linalg.norm(expected-points,axis=1)>minimum)&(cKDTree(prior).query(expected)[0]<=error)
            return valid,[past['step'] for past,_ in candidates]

        reference_steps=[v[0] for v in views]
        own=ownership(points,primary['instance'])
        if own.sum()<max(24,math.ceil(.20*len(points))):
            settled=settled_after_turn()
            if settled is None or settled[0].sum()<max(24,math.ceil(.20*len(points))):return
            own,reference_steps=settled
        core=cKDTree(local[own])
        # The fingers can hide the contact patch. A registered, co-moving tip can
        # still locate the footprint for a stationary opening, never carve obstacles.
        jaw_distance=float(core.query([0,0,0])[0])
        projection_only=jaw_distance>.5*.074*frame['gripper_opening']+2*error
        if projection_only and not allow_projection:return
        members=[entry(primary,own)]
        surfaces=[local[own]]
        for item in peers:
            i=item.get('instance')
            if (not i or item is primary or item['status']!='observed' or not item['visible']
                    or item['category']!=primary['category'] or item['session_id']!=self.session_id
                    or item.get('first_seen_step',0)<=rel['close_step'] or not item.get('resource_handle')
                    or i['step']!=step or i['observation_id']!=frame['artifact_id']):continue
            previous=self.objects.get(item['object_id'])
            if (not previous or not previous.get('instance') or not previous.get('visible')
                    or previous['artifact_id']!=self.frames[step-1]['artifact_id']
                    or previous['status']!='observed' or previous['last_seen_step']!=step-1
                    or previous['session_id']!=self.session_id or previous['track_id']!=item['track_id']):continue
            part=self._array(frame['artifact_id'],i['point_cloud_ref'])
            before=self._array(previous['artifact_id'],previous['instance']['point_cloud_ref'])
            old=self.gripper_frame(before,self.frames[step-1])
            now=self.gripper_frame(part,frame)
            keep=ownership(part,i)&(cKDTree(old).query(now)[0]<=error)
            if keep.sum()<24:continue
            # Restrict mixed masks to supported components touching the measured core.
            idx=np.flatnonzero(keep)
            tree=cKDTree(now[idx])
            near=core.query(now[idx])[0]<=2*error
            if not near.any():continue
            from scipy.sparse.csgraph import connected_components
            graph=tree.sparse_distance_matrix(tree,error,output_type='coo_matrix')
            _,labels=connected_components(graph,directed=False)
            keep[idx]=np.isin(labels,labels[near])
            if keep.sum()<24:continue
            surfaces.append(now[keep])
            members.append(entry(item,keep))
        source=self.resources[rel['source_handle']]
        close=self.frames[rel['close_step']]
        original=self.gripper_frame(self._array(source.artifact,source.cloud),close)
        source_tree=cKDTree(original)
        source_error=float(max(np.median(source_tree.query(part)[0]) for part in [local,*surfaces[1:]]))
        registered=source_error<=2*error
        if projection_only and not registered:return
        return dict(source_error_m=source_error,source_registered=registered,
                    projection_only=projection_only,jaw_distance_m=jaw_distance,
                    source=dict(artifact=source.artifact,instance=source.instance,
                        position=close['tcp_position_m'],orientation=close['tcp_orientation_xyzw']),
                    episode_id=self.episode,owner_acb=rel['owner_acb'],subject=rel['subject'],
                    grip_operation_id=rel['grip_operation_id'],session_id=self.session_id,step=step,
                    artifact=frame['artifact_id'],position=frame['tcp_position_m'],
                    orientation=frame['tcp_orientation_xyzw'],error_m=error,
                    reference_steps=reference_steps,members=members,
                    extent_tcp_m=np.ptp(np.vstack(surfaces),axis=0).tolist())

    def _motion_views(self,rel,sample):
        """Bind the existing two motion baselines and close frame only for collision checks."""
        if (not sample or sample.get('projection_only') or rel.get('status')!='PASS'
                or rel.get('monitor_status')!='CONSISTENT' or len(sample.get('reference_steps',()))!=2):
            return sample
        near,far=sample['reference_steps']
        close=rel['close_step']
        if not close<far<near<sample['step']:return sample
        now=self.frames[sample['step']]
        views=[]
        for step in (near,far,close):
            past=self.frames.get(step)
            if (not past or past.get('step')!=step or past.get('episode_id')!=sample['episode_id']
                    or not now.get('camera_id') or past.get('camera_id')!=now['camera_id']
                    or not past.get('artifact_id') or not past.get('gripper_opening',0)>.05
                    or not abs(past['gripper_opening']-now['gripper_opening'])<.08):
                return sample
            views.append(dict(step=step,artifact=past['artifact_id'],position=past['tcp_position_m'],
                              orientation=past['tcp_orientation_xyzw']))
        return dict(sample,motion_views=views)

    def _payload_input(self,rel,*,plate=False):
        """Only a stationary plate release may use a registered partial view."""
        sample=rel.get('payload')
        if not sample and plate:
            sample=rel.get('plate_projection')
            if not sample or not sample.get('source_registered'):return
        if not sample:return
        source=self.resources.get(rel.get('source_handle'))
        if (not source or sample['source']['instance']!=source.instance or sample['source']['artifact']!=source.artifact
                or self.canonical(sample['members'][0]['object_id'])!=rel['subject']
                or rel['monitor_status']!='CONSISTENT'
                or not self._carrying(rel) or sample['session_id']!=self.session_id
                or sample['artifact']!=self.robot['artifact_id'] or sample['step']!=self.latest_perception_step
                or self._grip_fence.get(rel['owner_acb'])!=rel['grip_operation_id']
                or any(sample[k]!=rel[k] for k in ('subject','owner_acb','episode_id','grip_operation_id'))):
            raise ValueError('stale_payload_geometry')
        for view in [sample,*sample.get('history',[])]:
            if (any(view[k]!=sample[k] for k in ('episode_id','owner_acb','subject','grip_operation_id','session_id'))
                    or self.frames[view['step']]['artifact_id']!=view['artifact']):
                raise ValueError('payload_history_mismatch')
            for m in view['members']:
                rec=self.resources.get(m['handle'])
                if (not rec or rec.episode!=self.episode or rec.session_id!=self.session_id
                        or rec.artifact!=view['artifact'] or rec.instance!=m['instance_id']
                        or rec.producer_object!=m['object_id']):
                    raise ValueError('payload_resource_mismatch')
        return sample

    def _retention_sample(self,relation,step,peers):
        import numpy as np
        from scipy.spatial import cKDTree
        start=time.thread_time_ns()
        frame=self.frames[step]
        current=dict(relation,observed_step=step,last_processed_step=step,metrics={},payload=None)
        current.pop('plate_projection',None)
        oid=relation['subject']
        samples=[s for s in peers if self.canonical(s['object_id'])==oid]
        def finish(status,reason):
            current.update(monitor_status=status,reason=reason,cpu_ms=(time.thread_time_ns()-start)/1e6)
            if status=='CONSISTENT':
                try:
                    sample=self._payload_geometry(current,frame,peers,samples[0],allow_projection=True)
                    if sample and sample['projection_only']:
                        current['plate_projection']=sample
                    elif sample:
                        last=relation.get('payload')
                        if (last and last['step']==step-1 and all(last[k]==sample[k] for k in
                                ('episode_id','owner_acb','subject','grip_operation_id','session_id'))):
                            sample['history']=[{k:v for k,v in last.items() if k!='history'}]
                        current['payload']=sample
                        current['payload_reoriented']=not sample['source_registered']
                except (ValueError,KeyError,TypeError,OSError) as exc:
                    current['metrics']['payload_unavailable']=str(exc)
            if status=='CONSISTENT' and (relation.get('initial_verification_id') or current['payload'] or current.get('plate_projection')):
                current['last_positive_step']=step
            if status=='SUSPECTED_LOSS':current['status']='UNKNOWN'
            return current
        if len(samples)>1 or any(v['status']=='identity_uncertain' for v in samples):
            return finish('SUSPECTED_LOSS','identity_conflict')
        item=samples[0] if samples else {}
        i=item.get('instance') or {}
        if (not item.get('visible') or item.get('status')!='observed' or i.get('frame_id')!='base'
                or i.get('step')!=step or i.get('observation_id')!=frame['artifact_id']
                or self.canonical(i.get('object_id'))!=oid):
            return finish('OCCLUDED','no_current_measurement')
        if not relation.get('initial_verification_id'):
            # The same two displaced depth views, static-surface exclusion and
            # jaw/registration checks apply even before the first semantic PASS.
            finish('CONSISTENT','measured_co_motion')
            if current['payload'] or current.get('plate_projection'):
                return current
            return finish('OCCLUDED','no_confirmed_payload_surface')
        anchor=self.frames[relation['anchor_step']]
        if step==relation['anchor_step']:
            current['anchor_point_cloud_ref']=i['point_cloud_ref']
            return finish('CONSISTENT','verified_anchor')
        if not relation['anchor_point_cloud_ref']:
            return finish('OCCLUDED','missing_anchor_geometry')
        local=self.gripper_frame
        try:
            if self.anchor is None or self.anchor[0]!=relation['initial_verification_id']:
                cloud=self._array(anchor['artifact_id'],relation['anchor_point_cloud_ref'])
                self.anchor=(relation['initial_verification_id'],cKDTree(local(cloud,anchor)))
            points=self._array(frame['artifact_id'],i['point_cloud_ref'])
            with np.load(self.root/'var/data/photos'/frame['artifact_id']/'rgbd.npz',allow_pickle=False) as rgbd:
                cam=rgbd['base_from_camera']
                depth=(points-cam[:3,3])@cam[:3,2]
                pixel=float(np.median(depth)/min(np.diag(rgbd['intrinsics'])[:2]))
            if not np.isfinite(pixel) or pixel<=0:return finish('OCCLUDED','invalid_depth')
            distance=self.anchor[1].query(local(points,frame),k=1)[0]
        except (KeyError,OSError,ValueError):
            return finish('OCCLUDED','geometry_unavailable')
        resolution=self.kernel.catalog.get('robot.move_tip').metadata['physical_contract']['position_resolution_m']
        epsilon=max(2*resolution,4*pixel)
        count=int(np.count_nonzero(distance<=epsilon))
        required=max(24,math.ceil(.20*len(points)))
        current['metrics']=dict(median_distance=float(np.median(distance)),epsilon=epsilon,
            rgbd_pixel_resolution_m=pixel,inlier_count=count,inlier_ratio=count/len(points),
            min_inliers=required,points=len(points),point_cloud_ref=i['point_cloud_ref'])
        if len(points)<24:return finish('OCCLUDED','insufficient_depth')
        if count>=required:return finish('CONSISTENT','gripper_frame_overlap')
        if count==0 and (frame['gripper_opening']<=.005 or
                np.min(distance)>np.linalg.norm(i['extent_m'])+epsilon):
            # A partial lift anchor and the newly visible tip may be disjoint.
            # Check the original grip-bound shape before inferring separation.
            # This cannot grant a PASS, remove obstacles or refresh the anchor.
            source=self.resources.get(relation.get('source_handle'))
            if (source and source.episode==self.episode and self.canonical(source.producer_object)==oid
                    and frame['gripper_opening']>.05 and len(points)>=required
                    and self._grip_fence.get(relation['owner_acb'])==relation['grip_operation_id']):
                try:
                    original=local(self._array(source.artifact,source.cloud),self.frames[relation['close_step']])
                    error=cKDTree(original).query(local(points,frame))[0]
                    current['metrics']['source_distance_m']=float(np.median(error))
                    if np.median(error)<=epsilon:
                        return finish('OCCLUDED','partial_source_surface')
                except (KeyError,OSError,ValueError):
                    pass
            return finish('SUSPECTED_LOSS','separated_cloud')
        return finish('OCCLUDED','insufficient_overlap')

    def inspection_frames(self, owner, history, attempt, photo):
        """Bind the last pre-descent image and the current image to one physical closure."""
        contact, close = attempt['contact'], attempt['closure']
        lift, current = attempt['inspection'], attempt['current_pose']
        if not self.episode or not self.frames or self.robot['artifact_id'] != photo['result']['artifact_id']:
            raise ValueError('stale_inspection_frame')
        operations = {o['id']: o for o in history if o.get('task_id') == owner
                      and o.get('state') == 'succeeded' and o.get('finished_at')}
        # Walk actual command runs, not predicted steps or a Policy-provided timestamp.
        last = self.latest_device_step
        first = last
        while first >= 0 and self.frames[first]['operation_id'] != lift['operation_id']:
            frame = self.frames[first]
            cmd = operations.get(frame['operation_id'])
            if (not cmd or cmd['capability'] != 'robot.move_tip' or frame['episode_id'] != self.episode
                    or not cmd['result'].get('command_completed')):
                raise ValueError('intervening_gripper_or_foreign_command')
            first -= 1
        if first < 0 or self.frames[last]['operation_id'] != current['operation_id']:
            raise ValueError('unbound_inspection_motion')
        step = first
        for receipt in (lift, close, contact):
            op = operations.get(receipt['operation_id'])
            if not op or not op['result'].get('command_completed'):
                raise ValueError('incomplete_inspection_chain')
            end = step
            while step >= 0 and self.frames[step]['operation_id'] == op['id']:
                if self.frames[step]['episode_id'] != self.episode:
                    raise ValueError('foreign_inspection_frame')
                step -= 1
            if end == step or end-step != op['result']['steps_used']:
                raise ValueError('grasp_step_binding_mismatch')
        before, after = self.frames[step], self.frames[last]
        if not self._measured_start(operations[current['operation_id']]):
            raise ValueError('unbound_measured_pose')
        prior = operations.get(before['operation_id'])
        if (not prior or prior['kind'] != 'command' or before['episode_id'] != self.episode
                or prior['finished_at'] > operations[contact['operation_id']]['started_at']
                or not prior['result'].get('command_completed')):
            raise ValueError('missing_pre_descent_frame')
        for frame in (before, after):
            fid = frame['artifact_id']
            root = (self.root/'var/data/photos').resolve()
            stamp = root/fid/'metadata.json'
            if stamp.resolve() != stamp or stamp.parent.parent != root:
                raise ValueError('invalid_inspection_path')
            meta = json.loads(stamp.read_bytes())
            if (meta['artifact_id'] != fid or meta['step'] != frame['step']
                    or meta['frame_id'] != frame['camera_id'] or frame['episode_id'] != self.episode):
                raise ValueError('inspection_metadata_mismatch')
        if before['camera_id'] != after['camera_id'] or photo['result']['frame_id'] != after['camera_id']:
            raise ValueError('incomparable_inspection_camera')
        # The device published the camera image within this ACB's actual approach.
        # Register that provenance without fabricating a snapshot or altering a receipt.
        if not self._owns_frame(owner, after['artifact_id']):
            raise ValueError('unauthorized_inspection_artifact')
        if not self._owns_frame(owner, before['artifact_id']):
            source = dict(artifact_id=before['artifact_id'], operation_id=prior['id'], acb_id=owner,
                          acquired_at=before['timestamp'], frame_id=before['camera_id'],
                          scope={'episode_id': self.episode, 'session_id': prior['owner']['session_id']})
            with self.store.transaction() as db:
                db.execute('INSERT OR IGNORE INTO native_artifacts VALUES(?,?,?,?)',
                           (before['artifact_id'], prior['id'], owner, json.dumps(source)))
            if not self._owns_frame(owner, before['artifact_id']):
                raise ValueError('conflicting_inspection_artifact')
        return before, after, self.frames[last-1]

    def _grip_scope(self,binding,step):
        return dict(episode_id=self.episode,owner_acb=binding['owner_acb'],
                    grip_operation_id=binding['grip_operation'],close_step=step,
                    source_handle=binding['handle'],candidate=binding['candidate'],
                    plan_operation=binding['plan_operation'])

    def _carrying(self,rel):
        """A bound, actually lifted attempt may proceed without claiming a verified hold."""
        if (not rel or rel.get('episode_id')!=self.episode or rel.get('status') not in ('PASS','UNKNOWN')
                or rel.get('monitor_status') not in ('CONSISTENT','OCCLUDED','SUSPECTED_LOSS')
                or not (rel.get('lift_operation') or rel.get('initial_verification_id'))):
            return False
        binding=self.bindings.get(rel['grip_operation_id'])
        source=self.resources.get(rel.get('source_handle'))
        return bool(source and source.episode==self.episode and self.canonical(source.producer_object)==rel['subject']
                    and binding and binding['owner_acb']==rel['owner_acb']
                    and binding['handle']==rel.get('source_handle')
                    and binding['candidate']==rel.get('candidate')
                    and binding['plan_operation']==rel.get('plan_operation'))

    def remaining_inputs(self,owner,params):
        """Authorize a suffix from a measured, bound grip, never from a caller pose."""
        grip=self.kernel.effects.grip_operation(owner,'ladder')
        rel=self.retention(owner,grip) if grip else None
        if (not self._carrying(rel)
                or self.error or self.latest_device_step!=self.latest_perception_step
                or rel['last_processed_step']!=self.latest_device_step):
            raise ValueError('current_active_grip_required')
        if params['before']!=self.robot.get('artifact_id'):
            raise ValueError('scene_changed_since_observation')
        history=self.kernel.acbs.agent.history(owner)
        attempt=measured_attempt(history,grip)
        if (not attempt or attempt['candidate']!=rel['candidate'] or attempt['plan_operation']!=rel['plan_operation']):
            raise ValueError('grasp_binding_mismatch')
        source,_=self.grasp_source(owner,attempt)
        if (source.handle!=rel['source_handle'] or self.canonical(source.producer_object)!=rel['subject']
                or params.get('object_frame') not in (None,params['before'],source.artifact)):
            raise ValueError('grasp_binding_mismatch')
        last=next((o for o in reversed(history) if o['kind']=='command' and o.get('started_at')
                   and not (o.get('result') or {}).get('reused')),None)
        if (not last or last['id']!=self.robot['operation_id'] or last['state']!='succeeded'
                or last['capability']!='robot.move_tip' or not self._measured_start(last)):
            raise ValueError('current_measured_pose_required')
        params.pop('object_frame',None)
        registration=self._registered_transit(rel,history)
        for field in ('instance_id','destination_id'):
            if registration and field=='instance_id':
                if self.resolve_id(params[field])!=rel['subject']:raise ValueError('grasp_identity_conflict')
                params.update(instance_id=source.instance,object_frame=source.artifact)
                continue
            info=self.measurement(params[field])
            if not info or info['observation_id']!=params['before']:
                raise ValueError('missing_current_measurement')
            self.resource(info['resource_handle'],owner)
            if (field=='instance_id')!=(info['canonical_object_id']==rel['subject']):
                raise ValueError('grasp_identity_conflict')
            params[field]=info['instance_id']
        active=self._active_route(rel,history)
        if active and self.canonical(active['destination_id'])!=info['canonical_object_id']:
            raise ValueError('grasp_destination_mismatch')
        parent=self.store.read(owner)
        suffix=parent.get('transport_request') or {}
        replan=(parent.get('runtime_kind')=='harness' and 'finished' not in suffix and suffix.get('grip')==grip
                and suffix.get('episode')==self.episode and suffix.get('epoch')==parent['agent_epoch']
                and suffix.get('target')==rel['subject'] and suffix.get('start')==last['id']
                and suffix.get('destination')==info['canonical_object_id'])
        if replan and (not self._payload_input(rel) or
                       (rel.get('status')!='PASS' and not self.minimal_trial(owner))):
            raise ValueError('confirmed_payload_required')
        payload=self._payload_input(rel,plate=bool(active and active.get('plate_destination')))
        return dict(replan_transport=replan,registered_grip=registration,plate_overlap=float(self.kernel.config.vision.get('plate_release_overlap',.8)),
                    plate_moves=rel.get('plate_moves',[]),grip_operation_id=grip,candidate_id=attempt['candidate'],start_operation_id=last['id'],
                    before=source.artifact,instance_id=source.instance,contact=attempt['observed_contact'],
                    payload=self._motion_views(rel,payload) if replan else payload)

    def plate_receipt(self,owner,subject,destination):
        rel=self.relations.get((subject,'held_by','gripper')) or {}
        ref=rel.get('plate_release')
        if (ref and rel['status']=='RELEASED' and ref['owner']==owner and ref['episode']==self.episode
                and ref['destination']==destination):
            # Pair the end of this opening with the post-retreat observation.
            # A streamed exposure need not have its own robot.snapshot receipt.
            frame=self.frames.get(ref['step'],{})
            if (ref.get('open_confirmed') and frame.get('operation_id')==ref['operation']
                    and self._motion_owners.get(ref['operation'])==owner and owner in self._scene_readers
                    and ref['step']<self.latest_device_step):
                item=self.measurement(subject,frame['artifact_id'])
                record=self.resources.get(item['resource_handle']) if item else None
                if (record and record.session_id==self.session_id and record.episode==self.episode
                        and record.owner_acb in (None,owner) and record.artifact==frame['artifact_id']
                        and record.instance==item['instance_id'] and record.producer_object==item['raw_object_id']):
                    try:
                        info,digest=self._instance_data(record.artifact,record.instance)
                    except (ValueError,OSError):
                        return ref
                    if digest==record.metadata_digest:
                        return dict(ref,at_open={k:info[k] for k in
                                    ('step','object_id','observation_id','center_m','extent_m')})
            return ref

    def released_surface(self,owner,key,release,frame):
        """Only an owned post-open surface can anchor stationary depth in a later frame."""
        if (not release.get('open_confirmed') or frame!=self.robot['artifact_id']
                or release['episode']!=self.episode or release['owner']!=owner
                or self.latest_device_step!=self.latest_perception_step
                or owner not in self._scene_readers):return
        oid=self.resolve_id(key)
        if not oid or self.measurement(oid):return
        if self.relations.get((oid,'held_by','gripper'),{}).get('plate_release',{}).get('operation')!=release['operation']:return
        for step in range(self.latest_device_step-1,release['step']-1,-1):
            stamp=self.frames.get(step)
            if not stamp or self._motion_owners.get(stamp.get('operation_id'))!=owner:return
            item=self.measurement(oid,stamp['artifact_id'])
            if not item:continue
            rec=self.resources[item['resource_handle']]
            if (rec.episode!=self.episode or rec.session_id!=self.session_id or rec.owner_acb not in (None,owner)
                    or rec.artifact!=stamp['artifact_id'] or rec.instance!=item['instance_id']
                    or rec.producer_object!=item['raw_object_id']
                    or self._instance_data(rec.artifact,rec.instance)[1]!=rec.metadata_digest):return
            return dict(instance_id=rec.instance,observation_id=rec.artifact,object_id=rec.producer_object,
                        name=item['name'],stationary_only=True)

    def pending_plate_retreat(self,owner):
        for rel in self.relations.values():
            ref=rel.get('plate_release')
            if (ref and ref['owner']==owner and ref['episode']==self.episode
                    and self.robot.get('operation_id')==ref['operation']):
                return ref

    def _measured_start(self, last):
        """The suffix planner uses the measured frame, never the missed setpoint."""
        pose=last['result']
        return (pose.get('command_completed') and pose.get('frame_id')=='base'
                and last['id']==self.robot.get('operation_id')
                and pose.get('position_m')==self.robot.get('tcp_position_m')
                and pose.get('orientation_xyzw')==self.robot.get('tcp_orientation_xyzw'))

    def _active_route(self,relation,history):
        if not self._carrying(relation):return
        if self.retention(relation['owner_acb'],relation['grip_operation_id']) is not relation:return
        suffix=relation.get('placement_operation')
        expected='placement.plan' if suffix else 'grasp.plan'
        plan=next((o['result'] for o in history if o['id']==(suffix or relation['plan_operation'])
                   and o['capability']==expected and o['state']=='succeeded'),None)
        if not plan or plan.get('status')!='PASS' or self.canonical(plan.get('object_id'))!=relation['subject']:return
        route=next((p for p in [plan.get('operation_plan'),*plan.get('alternatives',[])]
                    if p and p.get('candidate_id')==relation['candidate']),None)
        if (not route or route.get('trajectory_check')!='sampled_urdf_depth'
                or not route.get('release') or not route.get('transit')):return
        if suffix and (route.get('grip_operation_id')!=relation['grip_operation_id']
                or route.get('start_operation_id')!=relation.get('placement_start')
                or route.get('observation_id')!=relation.get('placement_frame')):return
        revision=relation.get('carry_revision')
        if revision and not suffix:
            if (revision['grip']!=relation['grip_operation_id'] or revision['plan']!=relation['plan_operation']
                    or revision['candidate']!=route['candidate_id'] or not route.get('plate_destination')):
                return
            route=dict(route)
            route.pop('clearance',None)
            route.update(revision['path'],start_operation_id=revision['start'])
            route.pop('inspection',None)
        return route

    def plate_hold(self,relation):
        if relation['status']=='PASS':return True
        # An unverified lift can acquire fresh, registered geometry in transit.
        return (relation['status']=='UNKNOWN' and relation.get('monitor_status')=='CONSISTENT'
                and bool(relation.get('payload') or relation.get('plate_projection'))
                and bool(self._payload_input(relation,plate=True)))

    def _carry_anchor(self,rel):
        # Only a measured, matched grip sample immediately preceding this
        # motion may bridge a label change. It never certifies the end pose.
        sample=rel.get('carry_sample') or {}
        step=sample.get('step')
        if (not step or not rel['close_step']<step<self.robot['step']
                or sample.get('grip')!=rel['grip_operation_id'] or not sample.get('instances')
                or sample.get('frame')!=self.frames.get(step,{}).get('artifact_id')):return
        origin=self.frames[step]['gripper_opening']
        for s in range(step+1,self.robot['step']+1):
            f=self.frames.get(s)
            if (not f or f['operation_id']!=self.robot['operation_id'] or f['gripper_opening']<=.05
                    or abs(f['gripper_opening']-origin)>=.08):return
        return step

    @staticmethod
    def _opening_waypoint(route):
        return route['release'] if route.get('place_on_support') else route['transit']

    def _registered_transit(self,rel,history):
        """Stationary opening only. Require fresh depth registration even after a label switch."""
        switched=(rel.get('monitor_status')=='SUSPECTED_LOSS' and rel.get('reason')=='separated_cloud')
        if (rel.get('payload') or rel.get('plate_projection') or not self._carrying(rel)
                or not switched and rel['monitor_status'] not in ('OCCLUDED','CONSISTENT')):return
        frame=self.robot
        last=next((o for o in reversed(history) if o['id']==frame.get('operation_id')),None)
        if not last or (not switched and (last.get('result') or {}).get('target_reached') is not False):return
        route=self._active_route(rel,history)
        if (not route or not route.get('plate_destination') or route.get('plate_action')
                or last['task_id']!=rel['owner_acb'] or last['state']!='succeeded'
                or last['capability']!='robot.move_tip' or not self._measured_start(last)
                or last['result'].get('target_position_m')!=self._opening_waypoint(route)['position_m']
                or self._grip_fence.get(rel['owner_acb'])!=rel['grip_operation_id']):return
        seen=rel.get('last_positive_step')
        anchor=self._carry_anchor(rel)
        if not anchor and (not seen or seen<=rel['close_step'] or self.frames.get(seen,{}).get('operation_id')!=last['id']):return
        close=self.frames[rel['close_step']]
        depth_check={}
        if switched:
            # A different tabletop body was already visible at this position
            # during closure. It cannot be the source that just left the jaws.
            other=self.measurement(rel['subject'])
            earlier=self.measurement(rel['subject'],close['artifact_id'])
            tol=self.kernel.catalog.get('robot.move_tip').metadata['physical_contract']['position_resolution_m']
            if (not other or not earlier or other['raw_object_id']!=earlier['raw_object_id']
                    or not seen or self.frames.get(seen,{}).get('operation_id')!=last['id']):return
            preexisting=(math.dist(other['center_m'],earlier['center_m'])<=2*tol
                    and math.dist(other['extent_m'],earlier['extent_m'])<=2*tol
                    and math.dist(earlier['center_m'][:2],close['tcp_position_m'][:2])>max(earlier['extent_m']))
            if not preexisting:
                # A track may jump onto the robot during transit. Only a
                # dimension impossible for the bound body permits testing
                # this hypothesis, and only against fresh non-robot depth.
                if (not other.get('instance_id') or not rel.get('initial_verification_id')
                        or other.get('observation_id')!=frame['artifact_id']):return
                urdf=self.kernel.config.vision.get('kinematics_urdf')
                if not urdf:return
                depth_check=dict(suspect_instance=other['instance_id'],urdf=urdf)
        if not anchor or depth_check:
            for step in range(seen,frame['step']+1):
                f=self.frames.get(step)
                if (not f or f['operation_id']!=last['id'] or f.get('gripper_opening',0)<=.05
                        or abs(f['gripper_opening']-close['gripper_opening'])>=.08):return
        src=self.resources[rel['source_handle']]
        return dict(frame=src.artifact,instance=src.instance,producer=src.producer_object,
                    contact=close['tcp_position_m'],contact_orientation=close['tcp_orientation_xyzw'],
                    position=frame['tcp_position_m'],orientation=frame['tcp_orientation_xyzw'],**depth_check,
                    resolution=self.kernel.catalog.get('robot.move_tip').metadata['physical_contract']['position_resolution_m'])

    def missed_plate_transport(self,relation,history):
        """Identify a completed, missed carry from its actual receipt, never a requested pose."""
        route=self._active_route(relation,history)
        if (not route or not route.get('plate_destination') or route.get('plate_action')
                or not (self.plate_hold(relation) or self._registered_transit(relation,history))
                or self._grip_fence.get(relation['owner_acb'])!=relation['grip_operation_id']):
            return
        last=next((o for o in reversed(history) if o['id']==self.robot.get('operation_id')),None)
        if (not last or last['task_id']!=relation['owner_acb'] or last['state']!='succeeded'
                or last['capability']!='robot.move_tip' or not self._measured_start(last)
                or last['result'].get('target_reached') is not False):
            return
        for stage in ('clearance','transit'):
            if stage in route and last['result'].get('target_position_m')==route[stage]['position_m']:
                return dict(stage=stage,motion=last['id'],grip=relation['grip_operation_id'],
                            source=relation['subject'],destination=route['destination_id'])

    def plate_reference(self,owner,key):
        """Optional unobstructed reference for the same live track, never a pickup mask."""
        first=self.frames.get(0)
        oid=self.resolve_id(key) if first else None
        if not oid or self._current(oid).get('track_id') is None:return
        ref=self.measurement(oid,first['artifact_id'])
        if not ref or 'plate' not in ref.get('name','').lower().split():return
        try:
            record,_=self.resource(ref['resource_handle'],owner)
        except (ValueError,OSError):return
        ref=dict(frame=record.artifact,instance=record.instance,
                 resolution=self.kernel.catalog.get('robot.move_tip').metadata['physical_contract']['position_resolution_m'])
        # With the hand empty, a preceding owned view can conservatively add
        # obstacles at a destination occluded by the current approach. Never
        # cross a grip, and never use it for opening or scoring.
        if self.robot.get('gripper_opening',0)>.95:
            for b in reversed(self.bindings.values()):
                if b['owner_acb']!=owner:continue
                if b.get('grip_operation'):break
                previous=self.resources.get(b['handle'])
                if not previous or previous.artifact==self.robot['artifact_id']:continue
                seen=self.measurement(oid,previous.artifact)
                if seen:
                    try:prior,_=self.resource(seen['resource_handle'],owner)
                    except (ValueError,OSError):break
                    ref['recent']=dict(frame=prior.artifact,instance=prior.instance)
                break
        return ref

    def _opening_reference(self,owner,key):
        """Offer a bounded set of clear, owned views of this track for stationary opening only."""
        ref=self.plate_reference(owner,key)
        if not ref:return
        oid=self.resolve_id(key)
        current=self._current(oid)
        track=current.get('track_id')
        if (track is None or current.get('session_id')!=self.session_id
                or current.get('artifact_id')!=self.robot['artifact_id']):return ref
        # Rank on depth sample count before inspecting the load, never on the
        # overlap a given exposure would produce. Keep step zero as a fallback.
        with self.store.connection() as db:
            rows=db.execute("""
                SELECT observation_ref,control_step FROM world_history w
                WHERE episode_id=? AND entity='object' AND object_id=?
                    AND control_step>0 AND control_step<?
                    AND json_extract(state_after,'$.status')='observed'
                    AND json_extract(state_after,'$.track_id')=?
                    AND json_extract(state_after,'$.session_id')=?
                    AND EXISTS(SELECT 1 FROM native_artifacts a WHERE a.id=w.observation_ref AND a.acb=?)
                GROUP BY observation_ref,control_step
                ORDER BY MAX(json_extract(state_after,'$.instance.quality.points')) DESC,control_step DESC
                LIMIT 3""",(self.episode,oid,self.robot['step'],track,self.session_id,owner)).fetchall()
        views=[]
        for artifact,step in rows:
            past=self.frames.get(step,{})
            if (not past.get('camera_id') or past['camera_id']!=self.robot.get('camera_id')
                    or past.get('artifact_id')!=artifact):continue
            item=self.measurement(oid,artifact)
            if not item or item['raw_object_id']!=oid:continue
            try:record,_=self.resource(item['resource_handle'],owner)
            except (ValueError,OSError):continue
            if (record.session_id==self.session_id and record.step==step and record.artifact==artifact
                    and record.instance==item['instance_id'] and record.producer_object==oid):
                views.append(dict(frame=artifact,instance=record.instance,step=step))
        return dict(ref,views=views) if views else ref

    def _reached_plate_transit(self,rel,route,history):
        # Stationary LADDER opening only. Do not extend this to a missed pose,
        # a generic waypoint, a disconnected track or an unobserved attempt.
        frame=self.robot
        if (not route.get('plate_destination') or route.get('plate_action')
                or rel.get('monitor_status') not in ('OCCLUDED','CONSISTENT')
                or rel.get('status') not in ('PASS','UNKNOWN')
                or self._grip_fence.get(rel['owner_acb'])!=rel['grip_operation_id']):
            return
        last=next((o for o in reversed(history) if o['id']==frame.get('operation_id')),None)
        if (not last or last['task_id']!=rel['owner_acb'] or last['state']!='succeeded'
                or last['capability']!='robot.move_tip' or not self._measured_start(last)
                or not last['result'].get('target_reached')
                or last['result'].get('target_position_m')!=self._opening_waypoint(route)['position_m']):
            return
        current=self._current(rel['subject'])
        if not current or current.get('track_id') is None:return
        seen=rel.get('last_positive_step')
        carry=rel.get('carry_sample') or {}
        sampled=(carry.get('grip')==rel['grip_operation_id'] and carry.get('instances')
                 and carry.get('frame')==self.frames.get(carry['step'],{}).get('artifact_id')
                 and self.frames.get(carry['step']+1,{}).get('operation_id')==last['id'])
        if sampled:seen=max(seen or 0,carry['step'])
        positive=(seen or 0)>rel['close_step']
        def stable_in_transit():
            return (positive and (sampled or self.frames.get(seen,{}).get('operation_id')==last['id'])
                    and all(self.frames.get(s,{}).get('gripper_opening',0)>.05 and
                            abs(self.frames[s]['gripper_opening']-self.frames[seen]['gripper_opening'])<.08
                            for s in range(seen,frame['step']+1)))
        if sampled:
            if stable_in_transit() and current.get('status') in ('not_visible','observed'):
                return dict(instance=None,producer=current['object_id'],tcp=frame['tcp_position_m'])
            return
        if current.get('status')=='not_visible' and not current.get('visible'):
            # Keep only the grip identity, never project its last visible cloud.
            # Later mask-only observations can advance last_seen_step.
            # They are neither a new depth anchor nor a loss of the old one.
            if (positive and seen<=current['last_seen_step']<=frame['step']
                    and current.get('session_id')==self.session_id
                    and self.registry.get((self.episode,self.session_id,current['track_id']))==current['object_id']
                    and stable_in_transit()):
                return dict(instance=None,producer=current['object_id'],tcp=frame['tcp_position_m'])
            return
        if (current.get('status')!='observed' or not current.get('visible')
                or current.get('artifact_id')!=frame['artifact_id'] or current.get('last_seen_step')!=frame['step']):return
        item=self.measurement(rel['subject'])
        if item:
            if item['resource_handle']!=current.get('resource_handle'):return
            # Rotation in the fingers can break the original registration. With
            # no earlier positive sample require both live footprints over this
            # plate. This grants a stationary open only, never retention PASS.
            return dict(instance=item['instance_id'],producer=item['raw_object_id'],tcp=frame['tcp_position_m'],
                        require_live_overlap=not positive)
        # A visible, bound track can lack a tabletop fit while suspended. Only
        # the measured TCP and plate enter this check. Never reuse stale points.
        if (positive and (rel['status']=='PASS' or stable_in_transit()) and current.get('session_id')==self.session_id
                and current.get('mask_ref') and current.get('geometry_error')
                and self.registry.get((self.episode,self.session_id,current['track_id']))==current['object_id']):
            return dict(instance=None,producer=current['object_id'],tcp=frame['tcp_position_m'])

    def minimal_trial(self,owner):
        return bool(owner and getattr(self,'minimal_ladder',False)
                    and getattr(self,'minimal_owner',None)==owner
                    and self.kernel.config.robot['backend']=='ladder')

    async def check_plate_open(self,op,relation):
        """Measure only the actual opening request, under the existing device lease."""
        history=self.kernel.acbs.agent.history(op.task_id)
        route=self._active_route(relation,history)
        if not route or not route.get('plate_destination') or route.get('plate_action'):return
        grip=relation['grip_operation_id']
        frame=self.robot
        if route.get('place_on_support'):
            from agentic.kernel.services.physical_evidence import _matching_contacts
            last=next((o for o in reversed(history) if o['id']==frame.get('operation_id')),None)
            if (not last or last['capability']!='robot.move_tip' or last['state']!='succeeded'
                    or last['task_id']!=op.task_id or not self._measured_start(last)
                    or last['result'].get('target_position_m')!=route['release']['position_m']
                    or not _matching_contacts([route['release']],last)):
                raise AgenticError('pose_precondition','Checked set-down has not been reached',
                                   dict(command_may_have_been_sent=False))
        dest=self.measurement(route['destination_id'])
        if not dest:raise AgenticError('pose_precondition','Missing current plate measurement')
        # An end-of-motion SWS exposure need not have a separate robot.snapshot.
        # Only the scene reader that owns this motion may consume its raw stream.
        if self._owns_frame(op.task_id,frame['artifact_id']):
            self.resource(dest['resource_handle'],op.task_id)
        else:
            record=self.resources.get(dest['resource_handle'])
            if (not record or op.task_id not in self._scene_readers
                    or self._motion_owners.get(frame['operation_id'])!=op.task_id
                    or record.owner_acb not in (None,op.task_id) or record.episode!=self.episode
                    or record.session_id!=self.session_id or record.artifact!=frame['artifact_id']
                    or record.instance!=dest['instance_id']
                    or self._instance_data(record.artifact,record.instance)[1]!=record.metadata_digest):
                raise AgenticError('unauthorized','Unbound destination exposure')
        # In the isolated experiment the reached, checked support waypoint
        # suffices. It says nothing about the outcome after opening.
        landed=(self.minimal_trial(op.task_id) and route.get('place_on_support')
                and last['result'].get('command_completed') and last['result'].get('target_reached'))
        if landed:
            sample=transit=registration=None
            check=dict(basis='measured_set_down',move=last['id'])
        else:
            sample,transit,registration,check=await self._check_projection(op,relation,route,frame,dest,history)

        origin=dict(position_m=frame['tcp_position_m'],orientation_xyzw=frame['tcp_orientation_xyzw'],speed_scale=1.)
        # The existing retreat displacement is relative to the actual release,
        # never an absolute target below it. Its check runs only after opening.
        retreat=dict(origin,position_m=[x+y-z for x,y,z in zip(origin['position_m'],
            route['retreat']['position_m'],route['release']['position_m'])])
        permission=dict(operation=op.id,observation_id=frame['artifact_id'],grip_operation_id=grip,
            destination_id=route['destination_id'],plate_check=check,resume_from=origin,retreat=retreat,
            destination_instance=dest['instance_id'],source_instance=(
                transit['instance'] if transit else sample['members'][0]['instance_id'] if sample else None))
        if registration:
            permission.update(source_instance=registration['instance'],source_frame=registration['frame'])
        if landed or (transit and not transit['instance']):
            # The unloaded retreat needs a bound object descriptor, but its
            # collision scene always uses the entire post-open RGB-D exposure.
            original=self.resources[relation['source_handle']]
            permission.update(source_instance=original.instance,source_frame=original.artifact)
        missed=self.missed_plate_transport(relation,history)
        if missed:
            permission.update(missed_transport=missed,owner_acb=op.task_id,episode_id=self.episode,
                              step=frame['step'],destination_handle=dest['resource_handle'])
            op.owner['sws_exposure']=frame['artifact_id']
        key=(relation['subject'],'held_by','gripper')
        self.commit(frame['step'],[('relation',key,dict(relation,plate_open=permission))],op.id)

    async def _check_projection(self,op,relation,route,frame,dest,history):
        grip=relation['grip_operation_id']
        sample=self._payload_input(relation,plate=True)
        transit=self._reached_plate_transit(relation,route,history)
        registration=self._registered_transit(relation,history)
        if not sample and not transit and not registration:
            raise AgenticError('pose_precondition','Missing current payload geometry')
        from agentic.kernel.services.physical_evidence import cpu_geometry
        threshold=float(self.kernel.config.vision.get('plate_release_overlap',.8))
        args=dict(operation='plate_overlap',before=frame['artifact_id'],destination_id=dest['instance_id'],
                  _plate_reference=self._opening_reference(op.task_id,route['destination_id']),
                  _held=dict(grip_operation_id=grip,payload=sample,plate_overlap=threshold,
                             reached_transit=transit,registered_grip=registration))
        if (sample and not route.get('place_on_support') and self.kernel.config.vision.get('kinematics_urdf') and not relation.get('carry_revision') and not relation.get('placement_operation')
                and not sample.get('projection_only')):
            args.update(correct_transit=route,urdf=self.kernel.config.vision['kinematics_urdf'])
        result=await cpu_geometry(self.kernel.config.vision['geometry_python'],self.root/'var/data/photos',args)
        self.refresh()
        if (self.robot is not frame or self.retention(op.task_id,grip) is not relation
                or self._payload_input(relation,plate=True) is not sample):
            raise AgenticError('pose_precondition','Grip or frame changed before plate opening')
        check=result.get('plate_check') or {}
        with self.store.transaction() as db:
            self.store.event(db,op.task_id,'sws.plate_overlap',dict(operation=op.id,grip=grip,
                step=frame['step'],frame=frame['artifact_id'],status=result['status'],check=check))
        if check.get('basis')!='measured_transit':transit=None
        allowed=(check.get('tcp_over_plate') if transit else
                 (sample or registration) and check.get('area_ok') and check['overlap']>=threshold)
        if result['status']!='PASS' or not allowed:
            if args.get('correct_transit') and result.get('replacement'):
                self._revise_carry(op,relation,frame,result['replacement'])
            raise AgenticError('pose_precondition',result.get('reason','plate_overlap_unavailable'),
                               dict(command_may_have_been_sent=False,plate_check=check))
        return sample,transit,registration,check

    async def check_plate_retreat(self,op,ref):
        from agentic.kernel.services.physical_evidence import cpu_geometry
        self.refresh()
        frame=self.robot
        if not ref.get('observation_id') or ref['operation']!=frame.get('operation_id'):
            raise AgenticError('pose_precondition','Release exposure changed before retreat')
        pose=ref['origin']
        route=dict(strategy='natural',resume_from=pose,transit=pose,release=pose,retreat=ref['retreat'])
        args=dict(operation='selected_scene',stage='retreat',unloaded_plate_retreat=True,route=route,
                  episode=self.episode,step=frame['step'],before=frame['artifact_id'],
                  instance=ref['source_instance'],object_frame=ref.get('source_frame') or ref['observation_id'],
                  destination=ref['destination_instance'],destination_frame=ref['observation_id'],
                  urdf=self.kernel.config.vision['kinematics_urdf'])
        result=await cpu_geometry(self.kernel.config.vision['geometry_python'],self.root/'var/data/photos',args)
        self.refresh()
        with self.store.transaction() as db:
            self.store.event(db,op.task_id,'sws.plate_retreat',dict(operation=op.id,step=frame['step'],
                release=ref['operation'],check=result))
        if self.robot is not frame or result['status']!='PASS':
            raise AgenticError('pose_precondition','Post-release retreat not clear',
                               dict(command_may_have_been_sent=False,check=result))
        op.owner['sws_exposure']=frame['artifact_id']

    def permits_segment(self,relation,params,*,release=False,operation=None):
        """Only a measured pose on the matched plan can authorize its next segment."""
        from agentic.kernel.services.physical_evidence import _matching_contacts
        history=self.kernel.acbs.agent.history(relation['owner_acb'])
        route=self._active_route(relation,history)
        if not route:return False
        last=next((o for o in reversed(history) if o['kind']=='command' and o.get('started_at')
                   and not (o.get('result') or {}).get('reused')),None)
        if not last or last['state']!='succeeded' or last['capability']!='robot.move_tip':return False
        if not self._measured_start(last):return False
        if route.get('plate_action'):
            # A suffix is permission for one action on one measured exposure.
            if route['start_operation_id']!=last['id'] or route['observation_id']!=self.robot['artifact_id']:
                return False
            try:sample=self._payload_input(relation)
            except ValueError:return False
            if not sample or not _matching_contacts([route['resume_from']],last):
                return False
            action=route['plate_action']
            if release:
                check=route['plate_check']
                return (action=='open' and check['area_ok'] and check['overlap']>=check['threshold']
                        and bool(_matching_contacts([route['release']],last)))
            return False  # Archived suffixes cannot authorize another adjustment or descent.
        if route.get('plate_destination') and release:
            approved=relation.get('plate_open') or {}
            if (not operation or approved.get('operation')!=operation
                    or approved['grip_operation_id']!=relation['grip_operation_id']
                    or approved['observation_id']!=self.robot['artifact_id']):return False
            if approved['plate_check'].get('basis')=='measured_set_down':
                return bool(self.minimal_trial(relation['owner_acb']) and route.get('place_on_support')
                            and last['id']==approved['plate_check']['move']
                            and last['result'].get('target_reached')
                            and _matching_contacts([route['release']],last))
            if approved['plate_check'].get('basis')=='measured_transit':
                transit=self._reached_plate_transit(relation,route,history)
                return bool(transit and approved['plate_check'].get('tcp_over_plate')
                            and (transit['instance']==approved['source_instance'] if transit['instance'] else
                                 approved.get('source_frame')==self.resources[relation['source_handle']].artifact))
            if approved['plate_check'].get('basis')=='registered_grip':
                ref=self._registered_transit(relation,history)
                return bool(ref and ref['frame']==approved.get('source_frame')
                            and ref['instance']==approved['source_instance'])
            return bool(self._payload_input(relation,plate=True))
        if release:
            end=route['release']
            return (last['result'].get('target_position_m')==end['position_m']
                    and bool(_matching_contacts([end],last)))
        # Only a plan with a checked set-down may descend from plate transit.
        path=[route[k] for k in ('resume_from','inspection','clearance','transit') if k in route]
        if not route.get('plate_destination') or route.get('place_on_support'):path.append(route['release'])
        # A repeated waypoint is eligible only for a state read. The adapter
        # must refuse it if any physical intervention or pose drift occurred.
        for waypoint in path:
            if (last['result'].get('target_position_m')==waypoint['position_m']
                    and _matching_contacts([waypoint],last)
                    and all(params.get(k)==waypoint[k] for k in ('position_m','orientation_xyzw','speed_scale'))):
                params['_reuse_only']=last['id']
                return True
        for previous,nxt in zip(path,path[1:]):
            if previous is route.get('resume_from'):
                # Only a fresh placement.plan may start at a missed inspection.
                if last['id']!=route['start_operation_id'] or not self._measured_start(last):continue
                if (math.dist(previous['position_m'],self.robot['tcp_position_m'])>=.005 or
                        abs(sum(a*b for a,b in zip(previous['orientation_xyzw'],self.robot['tcp_orientation_xyzw'])))<=math.cos(.10/2)):
                    continue
            elif (not _matching_contacts([previous],last)
                  or last['result'].get('target_position_m')!=previous['position_m']):continue
            if not all(params.get(k)==nxt[k] for k in ('position_m','orientation_xyzw','speed_scale')):continue
            return True
        return False

    def accept(self,op):
        result=op.result or {}
        step=self.latest_perception_step+1
        if self._inflight:
            scene,scheduled,previous=self._inflight
            self._inflight=None
            if scene==self.episode and previous==step-1:step=scheduled
        incoming=result.get('step')
        if (op.state=='succeeded' and result.get('status')=='PASS' and result.get('episode_id')==self.episode
                and result.get('session_id')==self.session_id and incoming in self.frames
                and incoming<=self.latest_perception_step):
            # Retain references in the journal. Never regress live measurements or the retention fence.
            self.commit(incoming,[('late_stream',None,dict(result,finished_at=op.finished_at,
                captured_at=self.frames[incoming]['timestamp'],superseded_by=self.latest_perception_step))],op.id)
            return
        if (op.state!='succeeded' or result.get('status')!='PASS' or result.get('step')!=step
                or result.get('episode_id')!=self.episode or self.session_id not in (None,result.get('session_id'))):
            self.error=result.get('reason') or 'tracking_continuity_lost'
            self._wake_readers()
            self.commit(step,[('error',None,dict(reason=self.error,operation_error=op.error))],op.id)
            return
        self.session_id=result['session_id']
        frame=self.frames[step]
        changes=[('stream',None,dict({k:v for k,v in result.items() if k!='tracks'},
                       captured_at=frame['timestamp'],previous_step=self.latest_perception_step,
                       coalesced=step-self.latest_perception_step-1,requested_by=sorted(self._demands.get(step,())),
                       evidence_frame=step in self._evidence_steps,
                       queue_s=op.queue_wait_s,requested_at=getattr(op,'created_at',None),
                       started_at=getattr(op,'started_at',None),finished_at=op.finished_at,lag=self.latest_device_step-step))]
        from collections import Counter
        counts=Counter(t['track_id'] for t in result['tracks'])
        seen=set()
        for track in result['tracks']:
            key=(self.episode,self.session_id,track['track_id'])
            oid=self.registry.setdefault(key,uuid5(UUID(self.session_id),str(track['track_id'])).hex)
            old=self.objects.get(oid)
            conflict=counts[track['track_id']]!=1 or oid in seen or (old and old['category']!=track['category'])
            seen.add(oid)
            state=dict(track,object_id=oid,visible=True,artifact_id=frame['artifact_id'],
                       first_seen_step=old.get('first_seen_step',old['last_seen_step']) if old else step,
                       last_seen_step=step,updated_at=frame['timestamp'],session_id=self.session_id,
                       status='observed' if track.get('position_m') else 'missing_depth')
            if not conflict and state['status']=='observed' and state.get('instance'):
                try:
                    info=state['instance']
                    if (info['object_id']!=oid or info['step']!=step or info['observation_id']!=frame['artifact_id']):
                        raise ValueError('foreign_track')
                    state['resource_handle']=self._publish(info,op,'stream',changes,self.session_id)
                except (KeyError,OSError,TypeError,ValueError) as exc:
                    conflict=True
                    state['resource_error']=str(exc)
            if conflict:
                state.update(status='identity_uncertain',position_m=None,instance=None)
            changes.append(('object',oid,state))
        peers=[m for kind,_,m in changes if kind=='object']
        for item in peers:self.reconcile_measurement(frame['artifact_id'],item,peers)
        for oid,old in self.objects.items():
            if oid not in seen and old['last_seen_step']<step and old['visible']:
                changes.append(('object',oid,dict(old,visible=False,status='not_visible',position_m=None,
                                bbox=None,mask_ref=None,instance=None,updated_at=frame['timestamp'])))
        for key,relation in self.relations.items():
            if (relation.get('episode_id')!=self.episode or relation.get('monitor_status') not in ('CONSISTENT','OCCLUDED','SUSPECTED_LOSS')
                    or step<relation['last_processed_step'] or step<relation.get('anchor_step',0)):continue
            changes.append(('relation',key,self._retention_sample(relation,step,peers)))
        self.commit(step,changes,op.id)

    async def consume(self):
        while True:
            try:
                self.refresh()
                if self.pending:
                    episode,oid=self.pending
                    if self.kernel.scheduler.events[oid].is_set():
                        self.pending=None
                        if episode==self.episode:self.accept(self.kernel.scheduler.operations[oid])
                if not self.pending:
                    if self.error or not self.categories or self.latest_perception_step>=self.latest_device_step:
                        if self.closing:return
                    elif self.episode:
                        step=self._next_frame()
                        self.submitting=dict(episode_id=self.episode,session_id=self.session_id,step=step,
                            artifact_id=self.frames[step]['artifact_id'],categories=list(self.categories))
                        task='world:'+self.episode
                        try:
                            oid=self.kernel.scheduler.submit(task,'perception.stream',self.submitting,
                                    owner=dict(source='world',session_id=task,acb_id=None))
                            self.pending=(self.episode,oid)
                        finally:self.submitting=None
            except Exception as exc:
                self.error='world_state_unavailable: '+str(exc)
                self._wake_readers()
                if self.subscriptions:self.emit('perception.unavailable',reason=self.error)
                (self.root/'var/log/world-error.log').write_text(self.error)
                if self.closing:return
            await asyncio.sleep(.01)

    def start(self):
        self.data.mkdir(parents=True,exist_ok=True)
        (self.root/'var/run/world-state-enabled').touch()
        self.consumer=asyncio.create_task(self.consume())

    async def close(self):
        self.closing=True
        self._wake_readers()
        if self.subscriptions:self.emit('perception.unavailable',reason='closing')
        if self.consumer:await self.consumer
        await self.worker.close()
        (self.root/'var/run/world-state-enabled').unlink(missing_ok=True)

    def authorize(self,artifact):
        self.refresh()
        op=self.kernel.scheduler.operations[identity.get()['operation_id']]
        if not op.owner.get('agent_epoch') or not self.episode:
            raise AgenticError('unauthorized','Current scene capture required')
        with self.store.connection() as db:
            row=db.execute('SELECT 1 FROM native_artifacts WHERE id=? AND acb=?',(artifact,op.task_id)).fetchone()
        if not row or not any(f['artifact_id']==artifact for f in self.frames.values()):
            raise AgenticError('unauthorized','Expected a caller-owned observation of this scene')

    def add_categories(self,categories):
        for category in categories:
            name=category.strip().casefold()
            if name and name not in self.categories:self.categories.append(name)

    async def register(self,artifact_id,categories):
        """Register task object names for continuous perception after an authorized snapshot."""
        self.authorize(artifact_id)
        from .physical_evidence import semantic_category
        self.add_categories(semantic_category(name) for name in categories)
        return dict(episode_id=self.episode,categories=list(self.categories),error=self.error)

    def get_robot_state(self):
        return dict(self.robot)

    def get_object(self,object_id):
        item=self._current(object_id)
        if not item:return None
        current=dict(item,object_id=self.canonical(object_id))
        current.pop('instance',None)
        if item['last_seen_step']!=self.latest_device_step and item['visible']:
            current.update(status='perception_pending',visible=None,position_m=None,bbox=None,mask_ref=None)
        return current

    def get_relations(self,object_id=None):
        return [dict(r,current=r['observed_step']==self.latest_device_step)
                for r in self.relations.values() if not object_id or self.canonical(r['subject'])==self.canonical(object_id)]

    def get_current_state(self):
        return dict(episode_id=self.episode,session_id=self.session_id,error=self.error,
                    latest_device_step=self.latest_device_step,latest_perception_step=self.latest_perception_step,
                    latest_state_version=self.version,robot=self.get_robot_state(),
                    perception_timing=(dict(self._latest_stream,current=self.latest_perception_step==self.latest_device_step,
                        age_s=time.time()-self._latest_stream['captured_at']) if self._latest_stream else None),
                    objects=[self.get_object(k) for k in self.objects if k not in self.object_aliases],relations=self.get_relations())

    def get_object_history(self,object_id):
        members=self._members(object_id)
        with self.store.connection() as db:
            return [dict(step=s,version=v,observation_ref=f,state=json.loads(body),operation_id=op)
                for s,v,f,body,op in db.execute('SELECT control_step,state_version,observation_ref,state_after,'
                'related_operation_id FROM world_history WHERE episode_id=? AND object_id IN ('+
                ','.join('?' for _ in members)+') ORDER BY state_version',(self.episode,*members))]

    def terminal_event(self,acb):
        from agentic.adapters.robot_ladder import episode_end
        event=episode_end(self.root)
        if event and event['acb']==acb and event['episode_id']==self.episode:
            return event

    def resolve_id(self,key):
        """An instance can identify an entity. It never supplies another frame's coordinates."""
        if not key or not self.episode:return None
        ids={key} if key in self.objects else set()
        with self.store.connection() as db:
            ids.update(r[0] for r in db.execute(
                "SELECT DISTINCT object_id FROM world_history WHERE episode_id=? AND entity='object' "
                "AND json_extract(state_after,'$.instance.instance_id')=? "
                "AND json_extract(state_after,'$.status')!='identity_uncertain'",(self.episode,key)))
        ids={self.canonical(i) for i in ids}
        if len(ids)!=1:return None
        oid=ids.pop()
        item=self._current(oid)
        if not item or item['status']=='identity_uncertain':return None
        tid=item.get('track_id')
        if tid is not None and self.canonical(self.registry.get((self.episode,self.session_id,tid)))!=oid:return None
        return oid

    def measurement(self,key,artifact_id=None):
        """Only measured geometry, in one specified exposure or the current device exposure."""
        oid=self.resolve_id(key)
        if not oid:return None
        if not artifact_id:
            current=self._current(oid)
            if (self.error or current['last_seen_step']!=self.latest_device_step or not current['visible']
                    or current['artifact_id']!=self.robot.get('artifact_id')):return None
            if current.get('track_id') is not None and self.latest_perception_step!=self.latest_device_step:return None
            artifact_id=current['artifact_id']
        members=self._members(oid)
        with self.store.connection() as db:
            rows=db.execute("SELECT state_after,related_operation_id,control_step FROM world_history "
                "WHERE episode_id=? AND entity='object' AND observation_ref=? AND object_id IN ("+
                ','.join('?' for _ in members)+") ORDER BY "
                "(json_extract(state_after,'$.instance.instance_id') IS ?) DESC,"
                "(object_id=?) DESC,state_version DESC",(self.episode,artifact_id,*members,key,key)).fetchall()
        for raw,op,step in rows:
            state=json.loads(raw)
            info=state.get('instance')
            if not info or not state['visible'] or state['status'] not in ('observed','unlinked_observation'):continue
            if (self.frames.get(step,{}).get('artifact_id')!=artifact_id or
                    info.get('observation_id')!=artifact_id or info.get('object_id')!=state['object_id'] or self.canonical(info['object_id'])!=oid or
                    info.get('step')!=step or info.get('frame_id')!='base'):return None
            if state.get('track_id') is not None and state.get('session_id')!=self.session_id:return None
            handle=self.resource_index.get((artifact_id,info['instance_id']))
            if not handle:continue
            return dict(info,raw_object_id=info['object_id'],canonical_object_id=oid,resource_handle=handle,
                        measurement_operation_id=self.resources[handle].producer_operation,rgbd_ref=artifact_id+'/rgbd.npz')
        return None

    def reference(self,key,history,frame=None):
        """Project a real stream measurement, anchored in the caller's camera receipts."""
        oid=self.resolve_id(key)
        if not oid:return None
        members=self._members(oid)
        photos={o['result']['artifact_id'] for o in history if o['capability']=='robot.snapshot'
                and o['state']=='succeeded' and o['result'].get('image_available')}
        with self.store.connection() as db:
            rows=db.execute("SELECT observation_ref, json_extract(state_after,'$.instance.instance_id') "
                "FROM world_history WHERE episode_id=? AND entity='object' AND object_id IN ("+
                ','.join('?' for _ in members)+") AND json_extract(state_after,'$.status')='observed' ORDER BY state_version DESC",
                (self.episode,*members)).fetchall()
        for fid,iid in rows:
            if fid not in photos or not iid or (frame and fid!=frame):continue
            if not frame and key not in members and key!=iid:continue
            info=self.measurement(iid,fid)
            if info and info['instance_id']==iid:
                return dict(id=info['measurement_operation_id'],result=info)

    async def read(self,artifact_id,object_id=None,history=False,instance_id=None,at_artifact_id=None):
        """Read shared sensor state authorized by this task's scene observation. Stale positions are withheld."""
        self.authorize(artifact_id)
        if not object_id and not instance_id:return self.get_current_state()
        oid=self.resolve_id(object_id or instance_id)
        if not oid or (instance_id and self.resolve_id(instance_id)!=oid):
            return dict(status='UNKNOWN',reason='unresolved_or_conflicting_identity')
        object_id=oid
        if at_artifact_id:self.authorize(at_artifact_id)
        result=dict(object=self.get_object(oid),relations=self.get_relations(oid),
                    measurement=self.measurement(instance_id or oid,at_artifact_id))
        if not result['measurement']:
            result.update(status='UNKNOWN',reason='perception_pending' if not at_artifact_id
                and self.latest_device_step>self.latest_perception_step else 'measurement_unavailable')
        if history:result['history']=self.get_object_history(object_id)
        return result

    @staticmethod
    def pose_change(source,current,resolution):
        # Same calibrated base. A fitted major axis has no directed end (yaw modulo pi).
        shift=math.dist(source['center_m'],current['center_m'])
        yaw=abs(math.remainder(current['yaw_rad']-source['yaw_rad'],math.pi))
        if not math.isfinite(shift+yaw):raise AgenticError('evidence','Invalid target geometry')
        return dict(shift_m=shift,yaw_change_rad=yaw,changed=shift>=resolution or yaw>=.10)

    @staticmethod
    def contact_resolution(source,current,resolution):
        # A partially covered target can shift its measured centroid at approach.
        # Keep the contact only within both observed half-widths, capped at 3 TCP
        # resolutions. The selected path must still pass the current depth check.
        widths=[x for view in (source,current) for x in (view.get('extent_m') or [])[:2]]
        if len(widths)!=4 or not all(math.isfinite(x) and x>0 for x in widths):return resolution
        return max(resolution,min(3*resolution,min(widths)/2))

    def _contact_patch_matches(self,record,source,current,tip,tol):
        # Partial occlusion changes the fitted centre. Require one intact
        # longitudinal end and the measured contact neighbourhood itself.
        import numpy as np
        from scipy.spatial import cKDTree
        length,width,height=source['extent_m']
        a,b,c=current['extent_m']
        if (a>=length-tol or abs(width-b)>tol or abs(height-c)>tol or a<=b
                or source['name']!=current['name']):return False
        def ends(info):
            angle=info['yaw_rad']
            axis=np.array([math.cos(angle),math.sin(angle)])
            return np.asarray(info['center_m'][:2])+np.array([[-1],[1]])*axis*info['extent_m'][0]/2
        if cKDTree(ends(source)).query(ends(current))[0].min()>tol:return False
        old=self._array(record.artifact,record.cloud)
        live=self._array(current['observation_id'],current['point_cloud_ref'])
        def patch(points):
            return points[np.linalg.norm(points[:,:2]-tip[:2],axis=1)<=min(width,b)/2]
        x,y=patch(old),patch(live)
        if min(len(x),len(y))<24:return False
        return all(np.quantile(cKDTree(ref).query(pts)[0],.9)<=tol
                   for ref,pts in ((old,live),(x,y),(y,x)))

    def selected_waypoint(self,owner,params):
        """Only an exact, owned, checked waypoint identifies a pre-grip dependency."""
        for ident,b in reversed(self.bindings.items()):
            if b['owner_acb']!=owner or ident!=b['plan_operation']:continue
            with self.store.connection() as db:
                row=db.execute('SELECT body FROM native_operations WHERE acb=? AND id=?',(owner,ident)).fetchone()
            if not row:continue
            op=json.loads(row[0])
            result=op.get('result') or {}
            if op['state']!='succeeded' or result.get('status')!='PASS':continue
            for route in [result.get('operation_plan'),*result.get('alternatives',[])]:
                if not route or route.get('trajectory_check')!='sampled_urdf_depth':continue
                for name in ('approach_via','approach','contact'):
                    if name in route and all(params.get(k)==route[name].get(k)
                            for k in ('position_m','orientation_xyzw')):
                        return ident,route,name

    async def check_pickup(self,owner,plan_id,route,stage,frame,latest):
        from agentic.kernel.services.physical_evidence import cpu_geometry
        record,source=self.resource(self.bindings[plan_id]['handle'],owner)
        if (latest['observation_id']!=frame['artifact_id'] or
                self.canonical(record.producer_object)!=latest['canonical_object_id']):
            raise AgenticError('evidence','Unbound current measurement')
        _,current=self.resource(latest['resource_handle'],owner)
        resolution=self.kernel.catalog.get('robot.move_tip').metadata['physical_contract']['position_resolution_m']
        tol=resolution
        if stage=='contact':
            resolution=self.contact_resolution(source,current,resolution)
        delta=self.pose_change(source,current,resolution)
        if delta['changed']:
            if not (stage=='contact' and delta['yaw_change_rad']<.10
                    and await asyncio.to_thread(self._contact_patch_matches,record,source,current,
                                                route['contact']['position_m'],tol)):
                return dict(delta,status='STALE',reason='target_pose_changed')
            delta.update(changed=False,contact_patch_registered=True)
        # Keep this exact candidate for background drift. Re-run its existing path checks,
        # using current calibrated depth (including untracked objects), not a category list.
        dst=self.measurement(route['destination_id'],record.artifact)
        if not dst:raise AgenticError('evidence','Missing original destination measurement')
        self.resource(dst['resource_handle'],owner)
        args=dict(operation='selected_scene',step=frame['step'],episode=self.episode,
                  before=frame['artifact_id'],instance=current['instance_id'],stage=stage,
                  destination_frame=record.artifact,destination=dst['instance_id'],
                  urdf=self.kernel.config.vision['kinematics_urdf'],route=route)
        reply=await cpu_geometry(self.kernel.config.vision['geometry_python'],self.root/'var/data/photos',args)
        return dict(delta,**reply)

    def _revise_carry(self,op,relation,frame,path):
        revision=dict(path=path,grip=relation['grip_operation_id'],plan=relation['plan_operation'],
                      candidate=relation['candidate'],start=frame['operation_id'],frame=frame['artifact_id'],rejected=op.id)
        key=(relation['subject'],'held_by','gripper')
        self.commit(frame['step'],[('relation',key,dict(relation,carry_revision=revision))],op.id)

    def _carry_views(self,rel,resolution,alternate=None):
        # Last confirmed surface and an independently displaced, same-source
        # measurement. Never carry identity across a grip or an opening change.
        seen=rel['close_step'] if alternate else rel.get('last_positive_step')
        # When the label was lost during inspection, use two actual lift
        # samples of the bound source. Never treat a mask as a positive hold.
        lifting=seen is None
        if lifting:seen=rel['close_step']
        if not rel['close_step']<=seen<self.robot['step']:return
        frames=self.frames
        views=[]
        for step in range(self.robot['step'],rel['close_step'],-1):
            f=frames.get(step)
            if not f or not .05<f.get('gripper_opening',0)<.95:return
            # A newly split label must register at closure and through the
            # lift. Fingers can still settle during that lift. Do not extend
            # a prior positive across a later change of aperture.
            if abs(f['gripper_opening']-self.robot['gripper_opening'])>=.08 and (
                    not alternate or step>=self.robot['step']-1 or rel.get('last_positive_step')
                    or not rel.get('lift_operation') or f.get('operation_id')!=rel['lift_operation']
                    or (self.robot.get('operation_id')!=rel['lift_operation'] and not self._carry_anchor(rel))):return
        end=self.robot['step'] if alternate or lifting else seen
        steps=range(rel['close_step']+1,end)
        for step in (steps if lifting else (seen,*steps)):
            f=frames[step]
            if lifting:
                if not views and math.dist(f['tcp_position_m'],self.robot['tcp_position_m'])<4*resolution:continue
                if views and math.dist(f['tcp_position_m'],views[0]['position'])<4*resolution:continue
            elif step!=seen and math.dist(f['tcp_position_m'],self.robot['tcp_position_m'])<4*resolution:continue
            item=self.measurement(alternate or rel['subject'],f['artifact_id'])
            if not item:
                if step==seen:return
                continue
            if views and item['raw_object_id']!=views[0]['source']:return
            views.append(dict(step=step,frame=f['artifact_id'],instance=item['instance_id'],
                         source=item['raw_object_id'],position=f['tcp_position_m'],orientation=f['tcp_orientation_xyzw']))
            if len(views)==3:return views
        if len(views)>=2:return views

    async def check_scene_changes(self,op,relation,resolution):
        """An additional scene check for drift; never authorize a segment on its own."""
        if op.capability!='robot.move_tip' or not self.current_instances(self.robot['artifact_id']):return
        history=self.kernel.acbs.agent.history(op.task_id)
        route=self._active_route(relation,history)
        if not route:return
        # A plate opening does not authorize another loaded move.
        if route.get('plate_action'):return
        with self.store.connection() as db:
            row=db.execute('SELECT body FROM native_inputs WHERE id=?',(op.id,)).fetchone()
        if not row:return
        params=json.loads(row[0])
        stage=next((k for k in ('clearance','transit','release') if route.get(k) and
            all(params.get(f)==route[k].get(f) for f in ('position_m','orientation_xyzw'))),None)
        if not stage or not self.permits_segment(relation,params) or '_reuse_only' in params:return
        if self.minimal_trial(op.task_id) and route.get('place_on_support'):
            # Original sampled trajectory, actual start and permits_segment
            # still apply. Only omit the second pass over streaming changes.
            with self.store.transaction() as db:
                self.store.event(db,op.task_id,'sws.trial_segment',dict(operation=op.id,
                    grip=relation['grip_operation_id'],step=self.robot['step'],stage=stage))
            return
        original,_=self.resource(relation['source_handle'],op.task_id)
        changed=[]
        candidates={}
        newly_seen=[]
        moving=[]
        for obj in self.objects.values():
            if (obj.get('status')!='observed' or not obj.get('visible') or not obj.get('instance')
                    or obj['artifact_id']!=self.robot['artifact_id'] or obj.get('last_seen_step')!=self.latest_device_step
                    or self.canonical(obj['object_id'])==relation['subject']):continue
            prior=self.measurement(obj['object_id'],original.artifact)
            if not prior or self.pose_change(prior,obj['instance'],resolution)['changed']:
                changed.append(obj['instance']['instance_id'])
                if (not prior and obj.get('track_id') is not None and obj.get('session_id')==self.session_id
                        and self.canonical(obj['object_id'])!=self.canonical(route['destination_id'])):
                    candidates[obj['instance']['instance_id']]=obj['object_id']
                if (obj.get('track_id') is not None and obj.get('session_id')==self.session_id
                        and self.canonical(obj['object_id'])!=self.canonical(route['destination_id'])):
                    moving.append(obj['instance']['instance_id'])
                if ('close_step' in relation and obj.get('first_seen_step',0)>relation['close_step']
                        and obj.get('session_id')==self.session_id
                        and obj.get('track_id') is not None and self.canonical(obj['object_id'])!=self.canonical(route['destination_id'])):
                    newly_seen.append(obj['instance']['instance_id'])
        payload=self._payload_input(relation)
        if not payload and (relation.get('payload_reoriented') or 'contact' not in route):
            raise AgenticError('pose_precondition','Remaining path requires current payload geometry')
        if not changed and not payload:return
        from agentic.kernel.services.physical_evidence import cpu_geometry
        dst=self.measurement(route['destination_id'],original.artifact)
        if not dst:raise AgenticError('pose_precondition','Missing bound destination for scene check')
        args=dict(operation='selected_scene',step=self.latest_device_step,episode=self.episode,
            before=self.robot['artifact_id'],instance=original.instance,object_frame=original.artifact,
            changed_instances=changed,stage=stage,destination_frame=original.artifact,
            payload=self._motion_views(relation,payload),grip_operation_id=relation.get('grip_operation_id'),
            destination=dst['instance_id'],urdf=self.kernel.config.vision['kinematics_urdf'],route=route)
        if (changed and route.get('plate_destination') and 'contact' in route
                and relation['monitor_status'] in ('OCCLUDED','CONSISTENT')
                and self.robot['gripper_opening']>.05 and self.latest_device_step>relation['close_step']+1):
            sample=relation.get('carry_sample') or {}
            continued=(stage=='transit' and sample.get('grip')==relation['grip_operation_id']
                       and sample.get('instances') and sample['step']>relation['close_step']
                       and sample['frame']==self.frames.get(sample['step'],{}).get('artifact_id')
                       and self.frames[sample['step']]['operation_id']==relation.get('lift_operation')
                       and all(self.frames.get(k,{}).get('operation_id')==self.robot['operation_id']
                               and .05<self.frames[k]['gripper_opening']<.95
                               for k in range(sample['step']+1,self.robot['step']+1)))
            if ((not payload or not payload.get('source_registered')) and relation.get('lift_operation')
                    and (self.robot.get('operation_id')==relation['lift_operation'] or continued)):
                close=self.frames[relation['close_step']]
                refs=[]
                end=sample['step'] if continued else self.robot['step']
                for step in range(end-1,close['step'],-1):
                    f=self.frames.get(step)
                    if (not f or f['operation_id']!=relation['lift_operation'] or f['camera_id']!=self.robot['camera_id']
                            or not .05<f['gripper_opening']<.95):break
                    if math.dist(f['tcp_position_m'],self.robot['tcp_position_m'])<4*resolution:continue
                    if refs and math.dist(f['tcp_position_m'],refs[0]['position'])<2*resolution:continue
                    refs.append(dict(frame=f['artifact_id'],step=step,position=f['tcp_position_m'],orientation=f['tcp_orientation_xyzw']))
                    if len(refs)==2:
                        args.update(lift_depth=dict(views=refs,close_step=close['step'],position=close['tcp_position_m'],orientation=close['tcp_orientation_xyzw'],
                                                   opening=self.robot['gripper_opening'],resolution=resolution),
                                    allow_carry_revision=not relation.get('carry_revision') and not relation.get('placement_operation'))
                        break
            live=self.measurement(relation['subject'])
            prior=self.measurement(relation['subject'],self.frames[self.latest_device_step-1]['artifact_id'])
            if moving and live and prior and live['raw_object_id']==prior['raw_object_id']:
                # A stale semantic label may now duplicate the current source
                # pixels. Check against an independently displaced source view.
                displaced=None
                steps=range(self.robot['step']-1,relation['close_step'],-1)
                if payload:steps=sorted(k for k in payload.get('reference_steps',[]) if k in steps)
                for step in steps:
                    f=self.frames.get(step)
                    if not f or f['gripper_opening']>=.95:break
                    if not payload and (f['gripper_opening']<=.05 or abs(f['gripper_opening']-self.robot['gripper_opening'])>=.08):break
                    if (step==self.latest_device_step-1 or math.dist(f['tcp_position_m'],self.robot['tcp_position_m'])<4*resolution):continue
                    prev=self.measurement(relation['subject'],f['artifact_id'])
                    if not prev:continue
                    if prev['raw_object_id']!=live['raw_object_id']:break
                    displaced=dict(instance=prev['instance_id'],step=step,frame=f['artifact_id'],
                                   position=f['tcp_position_m'],orientation=f['tcp_orientation_xyzw'])
                    break
                last=self.frames[self.robot['step']-1]
                args.update(live_source=dict(instance_id=live['instance_id'],object_id=live['raw_object_id'],
                    previous=prior,resolution=resolution,new=newly_seen,moving=moving,displaced=displaced,
                    position=last['tcp_position_m'],orientation=last['tcp_orientation_xyzw'],opening=self.robot['gripper_opening']),
                    allow_carry_revision=not relation.get('carry_revision') and not relation.get('placement_operation'))
            elif not payload and not live:
                # A label can switch to an already existing track. Keep both
                # identities intact and check the measured surfaces instead.
                views=self._carry_views(relation,resolution)
                if views:
                    if not relation.get('last_positive_step'):
                        close=self.frames[relation['close_step']]
                        args['source_at_close']=dict(position=close['tcp_position_m'],orientation=close['tcp_orientation_xyzw'])
                    args.update(carry_views=views,resolution=resolution,
                                allow_carry_revision=not relation.get('carry_revision'))
            if not payload and not args.get('carry_views') and candidates:
                # A hand occlusion may split the source before closure. Bind
                # only a new label observed at closure and during the lift.
                views={k:v for k,oid in candidates.items() if
                       (v:=self._carry_views(relation,resolution,oid))}
                if views:
                    if not relation.get('last_positive_step'):
                        close=self.frames[relation['close_step']]
                        args['source_at_close']=dict(position=close['tcp_position_m'],orientation=close['tcp_orientation_xyzw'])
                    args.update(close_views=views,resolution=resolution,
                                allow_carry_revision=not relation.get('carry_revision'))
        if payload and not relation.get('carry_revision') and not relation.get('placement_operation'):
            args['allow_carry_revision']=True
        check=await cpu_geometry(self.kernel.config.vision['geometry_python'],self.root/'var/data/photos',args)
        if (payload or args.get('lift_depth') or args.get('live_source') or args.get('carry_views') or args.get('close_views')) and (self.retention(op.task_id,relation['grip_operation_id']) is not relation
                        or self.robot['artifact_id']!=args['before']):
            raise AgenticError('pose_precondition','Grip or scene changed during payload check')
        with self.store.transaction() as db:
            self.store.event(db,op.task_id,'sws.obstacle_check',dict(operation=op.id,frame=args['before'],
                step=args['step'],instances=changed,stage=stage,check=check))
        if check.get('status')!='PASS':
            if args.get('allow_carry_revision') and check.get('replacement') and check['scene']==args['before']:
                self._revise_carry(op,relation,self.robot,check['replacement'])
            raise AgenticError('pose_precondition','Changed collision scene requires placement.plan',
                dict(command_may_have_been_sent=False,reason=check.get('reason'),
                     collision_review=dict(reason=check.get('reason'),stage=stage,
                         step=args['step'],frame=args['before'],grip=relation.get('grip_operation_id'),
                         blocker=check.get('blocker'))))

        matches=(check.get('payload') or {}).get('carried_instances',[])
        if matches:
            sample=dict(grip=relation['grip_operation_id'],step=args['step'],instances=matches,
                        frame=args['before'],anchor=relation.get('last_positive_step'))
            key=(relation['subject'],'held_by','gripper')
            self.commit(args['step'],[('relation',key,dict(relation,carry_sample=sample))],op.id)

    def plan_inputs(self,params):
        """Resolve aliases only after the caller has acquired the current camera exposure."""
        if not params.get('object_id') and not params.get('instance_id'):
            return dict(status='UNKNOWN',reason='missing_grasp_identity')
        for alias,field in [('object_id','instance_id'),('destination_object_id','destination_id'),(None,'next_instance_id')]:
            key=params.pop(alias,None) if alias else None
            other=params.get(field)
            if not key and not other:continue
            oid=self.resolve_id(key or other)
            if not oid or (key and other and self.resolve_id(other)!=oid):
                return dict(status='UNKNOWN',reason='unresolved_or_conflicting_identity',field=field)
            info=self.measurement(other or key)
            if not info:
                reason=self.error or ('perception_pending' if self.latest_perception_step<self.latest_device_step
                         else 'missing_current_measurement')
                return dict(status='UNKNOWN',reason=reason,field=field,object_id=oid,
                            device_step=self.latest_device_step,perception_step=self.latest_perception_step)
            if info['observation_id']!=params['before']:
                return dict(status='UNKNOWN',reason='scene_changed_since_observation')
            params[field]=info['instance_id']
            self.referenced.add(oid)

    async def planned(self,op,params,calculate):
        """Coalesce deterministic failures only for identical inputs in this physical scene."""
        frame=params['before']
        effective=dict(params)
        target=None
        effective.setdefault('backend',self.kernel.config.vision.get('grasp_backend','geometry'))
        effective.setdefault('top_k',3)
        for field in ('instance_id','destination_id','next_instance_id'):
            if field not in params:continue
            info=self.measurement(params[field])
            if not info or info['observation_id']!=frame or info['instance_id']!=params[field]:
                return dict(status='UNKNOWN',reason='measurement_changed',field=field)
            try:
                record,_=self.resource(info['resource_handle'],op.task_id)
                if field=='instance_id':target=record
            except (OSError,ValueError):
                return dict(status='UNKNOWN',reason='unavailable_measurement_resource',field=field)
            path=self.root/'var/data/photos'/info['mask_ref']
            if path.is_symlink() or path.resolve().parent.parent!=(self.root/'var/data/photos'/frame).resolve():
                raise AgenticError('evidence','Invalid scene mask')
            effective[field]=(info['canonical_object_id'],hashlib.sha256(path.read_bytes()).hexdigest())
        cache_key=(self.episode,op.task_id,json.dumps(effective,sort_keys=True))
        async with self.plan_locks.setdefault(cache_key,asyncio.Lock()):
            self.refresh()
            if frame!=self.robot.get('artifact_id'):return dict(status='UNKNOWN',reason='scene_changed_since_observation')
            prior=self.failed_plans.get(cache_key)
            if prior:
                operation,reason,detail=prior
                return dict(status='UNKNOWN',reason=reason,prior_operation_id=operation,reused_failure=True,
                            inference_batches=0,candidates=[],**detail)
            result=await calculate()
            self.refresh()
            if frame!=self.robot.get('artifact_id'):return dict(status='UNKNOWN',reason='scene_changed_during_planning')
            if result.get('status')=='PASS' and (not target or
                    (result.get('observation_id'),result.get('instance_id'),result.get('object_id'),result.get('point_cloud_ref'))
                    !=(target.artifact,target.instance,target.producer_object,target.cloud)):
                return dict(status='UNKNOWN',reason='plan_binding_mismatch')
            reason=result.get('reason')
            if result.get('status')=='UNKNOWN' and reason in (
                    'no_feasible_observed_transfer','no_executable_sample','no_ik_confirmed_grasp'):
                stages=result.get('rejected_stages',{})
                support=stages.get('support',0) or stages.get('unconfirmed_destination_surface',0)
                if support and not any(v for k,v in stages.items() if k not in ('support','unconfirmed_destination_surface')):
                    detail=dict(failure_stage='destination_support',supplement=(
                        'No measured site supported the payload footprint. Inspect the current destination only. '
                        'Use perception.locate with backend=grabcut, a tight visible region and a seed on the '
                        'support itself. Check the resulting mask and use that measurement if unambiguous.'))
                elif reason=='no_feasible_observed_transfer':
                    detail=dict(failure_stage='transfer_constraints',supplement='Review rejected_stages before changing the route or observation.')
                else:
                    detail=dict(failure_stage='grasp_constraints',supplement='Review contact, collision and IK rejections before changing inputs.')
                detail.update(rejected_stages=stages)
                self.failed_plans[cache_key]=(op.id,reason,detail)
                result.update(detail)
            return result

    def current_instances(self,frame):
        return [o['instance']['instance_id'] for o in self.objects.values() if o.get('instance')
                and o['status']=='observed' and o['artifact_id']==frame and o['visible']
                and o['last_seen_step']==self.latest_device_step]

    def on_operation(self,op):
        if op.capability not in ('robot.move_tip','robot.set_gripper','evidence.verify','perception.locate','grasp.plan','placement.plan'):return
        if op.state not in ('running','succeeded','failed','timed_out','cancelled'):return
        self.refresh()
        step=self.latest_device_step
        if step<0:return
        if op.capability in ('robot.move_tip','robot.set_gripper'):
            # Preserve measured endpoints before/after every segment and every frame of a grip.
            if step>self.latest_perception_step:self._evidence_steps.add(step)
            if op.state=='running' and (op.capability=='robot.set_gripper' or
                    self.kernel.effects.grip_operation(op.task_id,'ladder')):
                self._protected_ops.add(op.id)
        value=op.result or {}
        changes=[('operation',None,dict(name=op.capability,state=op.state,acb_id=op.task_id))]
        def relation(subject,predicate,other,status,refs,**details):
            if not subject or not other:return
            subject,other=self.canonical(subject),self.canonical(other)
            key=(subject,predicate,other)
            changes.append(('relation',key,dict(subject=subject,predicate=predicate,object=other,status=status,
                                               observed_step=step,evidence_refs=refs,**details)))
        if op.state=='succeeded':
            if op.capability=='perception.locate' and value.get('status')=='PASS' and value.get('object_id'):
                try:
                    handle=self._publish(value,op,'locate',changes)
                except (KeyError,OSError,TypeError,ValueError) as exc:
                    changes[0][2]['resource_error']=str(exc)
                    self.commit(step,changes,op.id)
                    return
                oid=value['object_id']
                if value.get('observation_id')==self.frames[step]['artifact_id'] and oid not in self.registry.values():
                    changes.append(('object',oid,dict(object_id=oid,track_id=None,category=value['name'],
                        resource_handle=handle,position_m=value.get('center_m'),bbox=value['region']['bounds'],score=None,instance=value,
                        mask_ref=value['mask_ref'],visible=True,artifact_id=value['observation_id'],
                        last_seen_step=step,updated_at=self.frames[step]['timestamp'],status='unlinked_observation')))
                    self.reconcile_measurement(value['observation_id'],changes[-1][2])
            if op.capability=='grasp.plan' and value.get('status')=='PASS':
                try:self._bind(op,None,changes)
                except (KeyError,OSError,TypeError,ValueError) as exc:
                    changes[0][2]['resource_error']=str(exc)
            if op.capability=='placement.plan' and value.get('status')=='PASS':
                path=value.get('operation_plan') or {}
                gid=self.kernel.effects.grip_operation(op.task_id,'ladder')
                current=self.retention(op.task_id,gid) if gid else None
                if (self._carrying(current)
                        and current['last_processed_step']==step==self.latest_perception_step
                        and path.get('grip_operation_id')==gid and path.get('candidate_id')==current['candidate']
                        and path.get('observation_id')==self.robot['artifact_id']
                        and path.get('start_operation_id')==self.robot['operation_id']
                        and self.canonical(value.get('object_id'))==current['subject']
                        and path.get('trajectory_check')=='sampled_urdf_depth'):
                    key=(current['subject'],'held_by','gripper')
                    changes.append(('relation',key,dict(current,placement_operation=op.id,
                        placement_start=path['start_operation_id'],placement_frame=path['observation_id'],
                        plate_open=path if path.get('plate_action')=='open' else None)))
            if op.capability=='robot.move_tip' and not value.get('reused') and self._measured_start(
                    {'id':op.id,'result':value}):
                gid=self.kernel.effects.grip_operation(op.task_id,'ladder')
                # The closed attempt becomes eligible after a measured upward probe.
                for key,rel in self.relations.items():
                    if (gid and rel.get('grip_operation_id')==gid and rel.get('owner_acb')==op.task_id
                            and rel['status']=='UNKNOWN' and not rel.get('monitor_status')):
                        close=self.frames[rel['close_step']]
                        if step>close['step'] and value['position_m'][2]>close['tcp_position_m'][2]:
                            lifted=dict(rel,lift_operation=op.id,observed_step=step,
                                        last_processed_step=step,monitor_status='OCCLUDED',
                                        reason='awaiting_retention_evidence')
                            if self.latest_perception_step==step:
                                peers=[o for o in self.objects.values() if o.get('artifact_id')==self.robot['artifact_id']]
                                lifted=self._retention_sample(lifted,step,peers)
                            changes.append(('relation',key,lifted))
                        break
            if op.capability=='robot.set_gripper':
                if value.get('target_opening')==0 and value.get('command_completed'):
                    self.anchor=None
                    for key,prior in self.relations.items():
                        if prior.get('monitor_status'):
                            relation(*key,'SUPERSEDED',[op.id])
                    attempt=measured_attempt(self.kernel.acbs.agent.history(op.task_id),op.id)
                    if attempt:
                        relation(attempt['object_id'],'interacting_with','gripper','CLOSED',[op.id])
                        try:binding=self._bind(op,attempt,changes)
                        except (KeyError,OSError,TypeError,ValueError) as exc:
                            changes[0][2]['resource_error']=str(exc)
                        else:
                            if self.robot.get('operation_id')==op.id:
                                relation(attempt['object_id'],'held_by','gripper','UNKNOWN',[op.id],
                                    **self._grip_scope(binding,step))
                elif value.get('target_opening')==1 and value.get('target_reached'):
                    for k in tuple(self._replacements):
                        if k[0]==op.task_id:self._replacements.pop(k)
                    self.anchor=None
                    for subject,predicate,other in self.relations:
                        if predicate in ('interacting_with','held_by') and other=='gripper':
                            prior=self.relations[subject,predicate,other]
                            if prior.get('owner_acb',op.task_id)!=op.task_id or prior.get('status')=='RELEASED':continue
                            extra={}
                            path=prior.get('plate_open')
                            if predicate=='held_by' and path and prior['status']!='FAIL':
                                extra['plate_release']=dict(owner=op.task_id,episode=self.episode,
                                    grip=prior['grip_operation_id'],operation=op.id,step=step,
                                    observation_id=path.get('observation_id'),
                                    source_instance=path.get('source_instance'),source_frame=path.get('source_frame'),
                                    destination_instance=path.get('destination_instance'),
                                    destination=self.canonical(path['destination_id']),retreat=path['retreat'],
                                    origin=path['resume_from'],threshold=path['plate_check']['threshold'],
                                    open_confirmed=bool(value.get('command_completed') and
                                                        abs(1.-value.get('opening',0.))<.05))
                            relation(subject,predicate,other,'RELEASED',[op.id],**extra)
            if op.capability=='evidence.verify' and not value.get('service_error') and value.get('effect') in ('payload_held','supported_by','inside'):
                predicate={'payload_held':'held_by'}.get(value['effect'],value['effect'])
                other='gripper' if predicate=='held_by' else value.get('destination_object_id')
                if predicate=='held_by':
                    oid=self.resolve_id(value.get('object_id'))
                    grip=(value.get('active_references') or {}).get('grip_operation_id')
                    if (oid and grip and grip==self.kernel.effects.grip_operation(op.task_id,'ladder')
                            and self.frames[step]['artifact_id'] in value.get('artifact_ids',[])
                            and 'grip_context' in value and value.get('reason')!='scene_changed_during_verification'):
                        held=self._begin_hold(op,oid,step)
                        if held:
                            if held.get('monitor_status')=='LOST':self.anchor=None
                            changes.append(('relation',(oid,predicate,other),held))
                else:relation(value.get('object_id'),predicate,other,value['status'],[op.id,*value['source_operation_ids']])
        self.commit(step,changes,op.id)
        if (op.state=='succeeded' and (op.capability=='grasp.plan' and op.id in self.bindings
                or op.capability=='evidence.verify' and value.get('effect') in ('supported_by','inside')
                and value.get('status') in ('PASS','FAIL') and not value.get('service_error'))):
            from agentic.kernel.services.physical_evidence import recovery_book
            subject=self.canonical(value.get('object_id'))
            destination=self.canonical((value.get('operation_plan') or {}).get('destination_id')
                                       or value.get('destination_object_id'))
            if subject and destination:
                with self.store.edit(op.task_id) as (_,row):
                    book=recovery_book(row,self.episode)
                    if op.capability=='grasp.plan':
                        book.setdefault('destinations',{})[subject]=destination
                    elif value['status']=='PASS':
                        book['completed'][subject]=dict(destination=destination,operation=op.id)
                    elif book['completed'].get(subject,{}).get('destination')==destination:
                        book['completed'].pop(subject)
        if op.capability=='evidence.verify' and op.state=='succeeded' and value.get('effect')=='payload_held':
            grip=(value.get('active_references') or {}).get('grip_operation_id')
            if grip and value.get('status')=='FAIL':
                from agentic.kernel.services.physical_evidence import register_failure
                register_failure(self,op.task_id,grip,verify=op)

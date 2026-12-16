"""ACB retention observations. Confirmed failures are published to the existing SWS grip fence."""
import asyncio
import json
import math
import time
from dataclasses import asdict, dataclass, field
from uuid import uuid4

from agentic.kernel.identity import identity
from agentic.kernel.services.physical_evidence import _matching_contacts, finger_evidence
from agentic.sdk.errors import AgenticError

PROMPT = """You are a verification daemon monitoring an ongoing robotic manipulation operation.

Your task is to determine whether a concrete physical execution failure has occurred.

Use the target identity, chronological RGB images, measured 6-DoF end-effector poses, gripper opening history, depth occupancy measurements, relative motion measurements and newly accumulated evidence.

The robot may execute arbitrary 6-DoF grasp poses.

Check whether:
1. The intended target moves together with the gripper.
2. The intended target remains on its original support.
3. The target has slipped or fallen.
4. A different object was grasped.

Important:
Depth occupancy measures spatial occupancy, not target-object identity.
High residual occupancy may come from the supporting surface, neighboring objects, the robot or the held object.
Gripper opening alone does not establish grasp success or failure.
Occlusion and missing observations are not evidence of physical failure.
The previous verification result is a historical assessment, not ground truth.
Distinguish past events from the current physical state.

Return PASS when actual observations support retention.
Return FAIL only when concrete observations support failed acquisition, object loss or wrong-object acquisition.
Return UNKNOWN when evidence is insufficient, conflicting or occluded.
Do not infer failure solely from numerical thresholds.

Return only compact JSON containing status, event, reason and evidence_steps.
Use null for event unless FAIL. For FAIL select one of the supplied monitor_events.
Cite only steps from the supplied images."""
FAILURES = ('grasp_failed', 'payload_lost', 'wrong_object_grasped')
TOPICS = ('device.state.updated','observation.frame.ready','object.observation.updated',
          'grasp.planned','operation.started','operation.completed','gripper.closed',
          'gripper.release.started','gripper.released','episode.ended','retention.updated')


@dataclass(frozen=True)
class VerificationTrigger:
    enabled: bool = True
    mode: str = 'shadow'
    initial_lift_m: float = .020
    translation_trigger_m: float = .030
    rotation_trigger_deg: float = 15
    gripper_change_trigger: float = .08
    min_request_interval_s: float = 1.
    max_inflight_per_daemon: int = 1
    max_calls_per_grasp: int = 3
    request_timeout_s: float = 30.

    def __post_init__(self):
        if (self.mode not in ('shadow','exceptions') or self.max_inflight_per_daemon != 1 or
                type(self.enabled) is not bool or type(self.max_calls_per_grasp) is not int or
                not 1 <= self.max_calls_per_grasp <= 3 or
                any(not math.isfinite(v) or v <= 0 for k,v in asdict(self).items()
                    if k not in ('enabled','mode'))):
            raise ValueError('Invalid verification configuration')

    def reasons(self, ctx, pose):
        t, r, g = pose_delta(pose, ctx.last_request_pose)
        if ctx.status=='PASS' and ctx.reliable_opening is not None and pose.get('gripper_opening') is not None:
            g=abs(pose['gripper_opening']-ctx.reliable_opening)
        reasons = set()
        if g is not None and g + 1e-12 >= self.gripper_change_trigger:
            reasons.add('gripper_opening_changed')
        if ctx.status == 'UNKNOWN' and (t + 1e-12 >= self.translation_trigger_m or
                                       r + 1e-12 >= self.rotation_trigger_deg):
            reasons.add('tcp_pose_changed')
        return reasons


def pose_delta(now, then):
    if not then:
        return None, None, None
    a,b = now['tcp_orientation_xyzw'],then['tcp_orientation_xyzw']
    dot = abs(sum(x*y for x,y in zip(a,b))) / (math.hypot(*a)*math.hypot(*b))
    opening,base = now.get('gripper_opening'),then.get('gripper_opening')
    return (math.dist(now['tcp_position_m'],then['tcp_position_m']),
            math.degrees(2*math.acos(min(1.,dot))),
            abs(opening-base) if None not in (opening,base) else None)


def parse_result(reply, steps):
    if reply.get('finish_reason') not in (None,'stop'):
        raise ValueError('incomplete_model_output')
    value = json.loads(reply.get('content') or '')
    if (not isinstance(value,dict) or set(value) != {'status','event','reason','evidence_steps'}
            or value['status'] not in ('UNKNOWN','PASS','FAIL')
            or not isinstance(value['reason'],str) or not value['reason'].strip()
            or (value['event'] not in FAILURES if value['status']=='FAIL' else value['event'] is not None)
            or not isinstance(value['evidence_steps'],list) or not value['evidence_steps']
            or any(type(s) is not int or s not in steps for s in value['evidence_steps'])):
        raise ValueError('invalid_verification_or_evidence_steps')
    return value


@dataclass
class EvidenceWindow:
    before: dict | None = None
    close: dict | None = None
    latest: dict | None = None
    previous_request: dict | None = None
    intermediate: list = field(default_factory=list)
    openings: list = field(default_factory=list)
    visibility: dict = field(default_factory=dict)
    cloud_anchor: tuple | None = None
    depth: dict = field(default_factory=dict)
    relative: dict = field(default_factory=dict)
    grasp_geometry: tuple | None = None
    empty_window: list = field(default_factory=list)

    def images(self):
        third = self.previous_request
        role = 'previous_verification'
        if not third and self.intermediate:
            third = self.intermediate[len(self.intermediate)//2]
            role = 'intermediate'
        items = [('before_grasp',self.before),('after_close',self.close),(role,third),('latest',self.latest)]
        seen,frames = set(),[]
        for role,frame in items:
            if not frame or frame['artifact_id'] in seen:
                continue
            seen.add(frame['artifact_id'])
            frames.append(dict(role=role,**{k:frame.get(k) for k in ('step','camera_id','artifact_id',
                'operation_id','timestamp','tcp_position_m','tcp_orientation_xyzw','gripper_opening')}))
        return frames


@dataclass
class VerificationContext:
    acb_id: str
    attempt_id: str
    agent_epoch: int
    graph_revision: int
    goal_generation: int
    episode_id: str
    device_instance: str
    grasp_generation: int
    plan_operation_id: str
    grasp_candidate_id: str
    target_object_id: str
    target_name: str
    source_resource_handle: str
    context_id: str = field(default_factory=lambda: uuid4().hex)
    phase: str = 'PREPARING'
    status: str = 'UNKNOWN'
    grip_operation_id: str | None = None
    window: EvidenceWindow = field(default_factory=EvidenceWindow)
    previous_model_result: dict | None = None
    latest_device_step: int = -1
    latest_observed_step: int = -1
    evidence_version: int = 0
    last_requested_evidence_version: int = 0
    last_request_pose: dict | None = None
    last_request_at: float | None = None
    pending_model_request: str | None = None
    pending_trigger_reasons: set = field(default_factory=set)
    model_call_count: int = 0
    failure_event: dict | None = None
    closed: bool = False
    releasing: bool = False
    budget_reported: bool = False
    contact: dict | None = None
    closure: dict | None = None
    inspection_id: str | None = None
    last_completed_request: dict | None = None
    reliable_opening: float | None = None
    last_anomaly_version: int = 0

    def binding(self):
        return {k:getattr(self,k) for k in ('acb_id','attempt_id','agent_epoch','graph_revision',
            'goal_generation','context_id','episode_id','device_instance','grasp_generation',
            'grasp_candidate_id','plan_operation_id','grip_operation_id','target_object_id',
            'target_name','source_resource_handle')}


@dataclass(frozen=True)
class VerificationEvent:
    event_type: str
    owner_acb_id: str
    episode_id: str
    grasp_generation: int
    grip_operation_id: str
    observed_step: int
    evidence_version: int
    evidence_refs: tuple
    request_id: str | None
    model_operation_id: str | None
    status: str
    reason: str
    failure_type: str | None = None


def depth_measurement(root, before, current, contact, fingers):
    from agentic.adapters.rgbd_evidence import depth_grasp
    result=depth_grasp(root,dict(before=before['artifact_id'],after=current['artifact_id'],
        positions=[contact['tcp_position_m'],current['tcp_position_m']],
        target={'_inspection':dict(fingers_stopped_on_something=fingers)}))
    m=result['measurements']
    values={k:m.get(k) for k in ('count_before','count_after','occupancy_ratio','unavailable_source_rays',
        'possible_occupancy_ratio','support_before','support_after','band_top_m')}
    return dict(values,valid=m['depth_evidence_valid'],measurement_steps=[before['step'],current['step']],
                missing_reason=None if m['depth_evidence_valid'] else m['depth_reason'],
                scope='Original region only. Cannot establish current transport retention.')


def pixel_resolution(world,frame,points):
    import numpy as np
    with np.load(world.root/'var/data/photos'/frame['artifact_id']/'rgbd.npz',allow_pickle=False) as rgbd:
        cam=rgbd['base_from_camera']
        pixel=np.median((points-cam[:3,3])@cam[:3,2])/min(np.diag(rgbd['intrinsics'])[:2])
    if not np.isfinite(pixel) or pixel<=0:
        raise ValueError('invalid_depth')
    return float(pixel)


def relative_measurement(world, anchor, current, resolution):
    import numpy as np
    from scipy.spatial import cKDTree
    def local(frame, ref):
        points=world._array(frame['artifact_id'],ref)
        return world.gripper_frame(points,frame),points
    ref,_=local(*anchor)
    now,points=local(*current)
    pixel=pixel_resolution(world,current[0],points)
    d=cKDTree(ref).query(now,k=1)[0]
    return dict(available=True,measurement_steps=[anchor[0]['step'],current[0]['step']],
        point_cloud_refs=[anchor[1],current[1]],match_ratio=float(np.mean(d<=max(2*resolution,4*pixel))),
        relative_displacement_m=(np.median(now,axis=0)-np.median(ref,axis=0)).tolist(),
        points=len(points),identity='linked_stream_track')


def _grasp_geometry(world, c):
    """Recover the fixed TCP-to-jaw transform from the bound candidate, once per attempt."""
    import numpy as np
    from scipy.spatial.transform import Rotation
    source,info=world.resource(c.source_resource_handle,c.acb_id)
    with world.store.connection() as db:
        row=db.execute('SELECT body FROM native_operations WHERE id=? AND acb=?',
                       (c.plan_operation_id,c.acb_id)).fetchone()
    plan=json.loads(row[0])['result']
    if (plan['observation_id'],plan['instance_id'],plan['point_cloud_ref'])!=(
            source.artifact,source.instance,source.cloud):
        raise ValueError('foreign_plan_geometry')
    candidate,=[p for p in plan['candidates'] if p['candidate_id']==c.grasp_candidate_id]
    folder=(world.root/'var/data/photos'/source.artifact).resolve()
    audit=world.root/'var/data/photos'/plan['audit_ref']
    if audit.resolve()!=audit or audit.parent.parent!=folder or audit.name!='plan.json':
        raise ValueError('foreign_hand_descriptor')
    descriptor=json.loads(audit.read_bytes())['descriptor']
    model=np.asarray(candidate['model_pose'])
    inverse=Rotation.from_quat(candidate['orientation_xyzw']).inv()
    axes=inverse.as_matrix() @ model[:3,:3]
    center=inverse.apply(model[:3,3]-candidate['position_m'])+axes @ descriptor['offset_open']
    # Full finger sweep encloses every opening, including a thin payload at zero readback.
    half=np.asarray(descriptor['extents_open'])/2
    if (half.shape!=(3,) or not np.all(half>0) or not np.allclose(axes.T@axes,np.eye(3),atol=1e-5)
            or not np.isfinite(center).all()):
        raise ValueError('invalid_hand_geometry')
    return source,info,world._array(source.artifact,source.cloud),center,axes,half


def empty_measurement(world, geometry, frame, record, resolution):
    """Require positive support and separation evidence. Neither a lost track nor a poor
    relative cloud match is evidence of an empty grasp.
    """
    import numpy as np
    from scipy.spatial import cKDTree
    from scipy.spatial.transform import Rotation
    source,original,reference,center,axes,half=geometry
    info,digest=world._instance_data(record.artifact,record.instance)
    if (digest!=record.metadata_digest or info['object_id']!=record.producer_object
            or info['point_cloud_ref']!=record.cloud or info['name']!=original['name']
            or record.step!=frame['step'] or record.artifact!=frame['artifact_id']
            or world.frames[source.step]['camera_id']!=frame['camera_id']):
        raise ValueError('unlinked_target_geometry')
    points=world._array(record.artifact,record.cloud)
    for cloud,meta in ((reference,original),(points,info)):
        if len(cloud)<24 or len(cloud)!=meta['quality']['points']:
            raise ValueError('incomplete_cloud')
    pixel=pixel_resolution(world,frame,points)
    tolerance=max(2*resolution,4*pixel)
    if not math.isfinite(tolerance) or resolution<=0:raise ValueError('invalid_resolution')
    support,now=original['support_z_m'],info['support_z_m']
    on_support=(abs(support-now)<=tolerance and
        all(np.min(np.abs(cloud[:,2]-z))<=tolerance and np.median(cloud[:,2])>z+tolerance
            for cloud,z in ((reference,support),(points,now))))
    # Compare both visible surfaces in base coordinates. A small exposed fragment
    # cannot stand in for the full object, even if it fits the original surface.
    residual=max(float(np.median(cKDTree(a).query(b,k=1)[0]))
                 for a,b in ((reference,points),(points,reference)))
    extent_error=float(np.max(np.abs(np.subtract(info['extent_m'],original['extent_m']))))
    at_source=residual<=tolerance and extent_error<=tolerance
    # A positive gap on any base axis separates the two entire enclosing boxes.
    # Include every measured point, even outliers, and the original object envelope.
    rotation=Rotation.from_quat(frame['tcp_orientation_xyzw'])
    jaw_center=frame['tcp_position_m']+rotation.apply(center)
    radius=np.abs(rotation.as_matrix() @ axes) @ half
    lo=np.minimum(points.min(0),reference.min(0))
    hi=np.maximum(points.max(0),reference.max(0))
    gap=float(np.max(np.maximum(lo-jaw_center,jaw_center-hi)-radius))
    return dict(available=True,source_step=source.step,artifact_id=frame['artifact_id'],
        resource_handle=record.handle,points=len(points),opening=frame['gripper_opening'],
        support_before_m=support,support_now_m=now,on_support=bool(on_support),
        surface_distance_m=residual,extent_error_m=extent_error,at_source=at_source,
        observed_center_m=np.median(points,axis=0).tolist(),
        separation_m=gap,tolerance_m=tolerance,separated=gap>tolerance)


class VerificationDaemon:
    """One lease, one physical gripper, independent generations, no command authority."""
    def __init__(self, kernel, row, lease, config=None, clock=time.monotonic):
        self.kernel,self.lease,self.world,self.models=kernel,lease,kernel.world,kernel.models
        self.store=kernel.acbs.store
        self.owner=kernel.acbs.agent.owner(row,'verification_shadow')
        self.key=row['acb_id']
        settings=dict(kernel.config.raw.get('verification',{}))
        if kernel.config.robot.get('backend')=='ladder':
            settings.setdefault('mode','exceptions')
        self.config=config or VerificationTrigger(**settings)
        self.clock=clock
        self.directory=kernel.config.root/'var/log'
        self.current=self.subscription=self.timer=self.job=self.reader=self.worker=self.expiry=None
        self.generation=0
        self.contexts={}
        self.plans={}
        self.measurements=asyncio.Queue()
        self.active=False
        self.last_sent=None

    def log(self,kind,ctx=None,**data):
        item=dict(timestamp=time.time(),kind=kind,mode=self.config.mode,acb_id=self.key)
        if ctx:
            item.update(ctx.binding(),phase=ctx.phase,status=ctx.status,evidence_version=ctx.evidence_version)
        item.update(data)
        filename='verification-requests.jsonl' if kind=='request' else 'verification-events.jsonl'
        with (self.directory/filename).open('a',encoding='utf8') as f:
            f.write(json.dumps(item,ensure_ascii=False,allow_nan=False)+'\n')
        return item

    def journal(self,kind,data):
        with self.store.transaction() as db:
            row=self.store.read(self.key,db)
            if (row['attempt_id'],row['agent_epoch'])!=self.lease or row['lease_until']<=time.time():
                return False
            self.store.event(db,self.key,kind,data)
        return True

    def live(self):
        try:
            self.kernel.acbs.check_owner(dict(self.owner,graph_revision=None))
            return self.active
        except AgenticError:
            return False

    def renew(self,deadline):
        if self.expiry:self.expiry.cancel()
        self.expiry=asyncio.get_running_loop().call_later(max(0,deadline-time.time()),self._expire)

    def _expire(self):
        if self.live():
            self.renew(self.store.read(self.key)['lease_until'])
        else:
            self._detach('lease_expired')

    async def start(self):
        if not self.config.enabled:return
        self.subscription=self.world.subscribe(self.owner,TOPICS)
        self.active=True
        self.renew(self.store.read(self.key)['lease_until'])
        self.worker=asyncio.create_task(self._measure())
        self.reader=asyncio.create_task(self.run())
        self.log('started',subscription=self.subscription.id,settings=asdict(self.config),owner=self.owner)
        self.world.emit('acb.lifecycle.changed',owner=self.key,state='monitoring_started',
                        subscription=self.subscription.id)

    def _detach(self,reason):
        if not self.active:return
        self.active=False
        if self.expiry:self.expiry.cancel()
        self.world.unsubscribe(self.subscription.id)
        self._finish(reason)
        for task in (self.worker,self.reader,self.job):
            if task and not task.done() and task is not asyncio.current_task():task.cancel()

    async def stop(self):
        if not self.subscription:return
        self._detach('acb_exited')
        await asyncio.gather(*(t for t in (self.reader,self.worker,self.job) if t),return_exceptions=True)
        self.log('stopped',contexts=len(self.contexts),model_requests=sum(c.model_call_count for c in self.contexts.values()))
        row=self.store.read(self.key)
        if (row['attempt_id'],row['agent_epoch'])==self.lease and row['lease_until']>time.time():
            self.world.emit('acb.lifecycle.changed',owner=self.key,state='monitoring_stopped')

    def _finish(self,reason):
        if self.timer:self.timer.cancel();self.timer=None
        c=self.current
        if not c:return
        c.closed=True
        if c.phase!='FAILED':c.phase='FINALIZED'
        self.current=None
        if self.job and not self.job.done():self.job.cancel()
        item=self.log('finalized',c,reason=reason,last_step=c.latest_device_step,
            last_result=c.previous_model_result,model_requests=c.model_call_count)
        self.journal('verification.finalized',item)

    def _valid(self,c):
        return (self.current is c and not c.closed and not c.releasing and c.phase=='MONITORING'
                and self.world.episode==c.episode_id and not self.world._ended
                and self.kernel.effects.device_instance('ladder')==c.device_instance
                and self.world._grip_fence.get(self.key)==c.grip_operation_id and self.live())

    async def measured(self):
        # A bounded caller drains only SWS notifications and CPU measurements.
        # In-flight model jobs have a separate lifetime.
        await self.subscription.queue.join()
        await self.measurements.join()

    async def run(self):
        async for e in self.subscription:
            if not self.live():
                self._detach('lease_invalid')
                return
            try:
                self._event(e)
            except Exception as exc:
                self.log('event_error',self.current,event_id=e.event_id,detail=str(exc))
                self._finish('inconsistent_event')
            finally:
                self.subscription.queue.task_done()

    def _prepare(self,e,plan,candidate):
        binding=self.world.bindings[plan]
        if binding['owner_acb']!=self.key:raise ValueError('foreign_plan')
        source,_=self.world.resource(binding['handle'],self.key)
        self._finish('superseded')
        self.generation+=1
        row=self.store.read(self.key)
        self.current=c=VerificationContext(self.key,*self.lease,row['graph_revision'],
            row.get('goal_generation',0),e.episode_id,e.device_instance,self.generation,
            plan,candidate,self.world.canonical(source.producer_object),source.name,source.handle)
        self.contexts[c.context_id]=c
        self.log('candidate_selected',c,observed_step=e.observed_step,operation_id=e.operation_id)

    def _select(self,e):
        # Use only the uniquely reached offered approach/contact. A model rank is not a binding.
        result=e.changes['receipt']
        if not result.get('target_reached') or result.get('reused'):return
        for plan,candidates in reversed(self.plans.items()):
            for field in ('position_m','approach_m'):
                options=[dict(c,position_m=c[field]) for c in candidates if c.get(field)]
                matches=_matching_contacts(options,dict(result=result))
                if len(matches)>1:return
                if matches:
                    cid=matches[0]['candidate_id']
                    c=self.current
                    if not c or (c.plan_operation_id,c.grasp_candidate_id)!=(plan,cid):
                        self._prepare(e,plan,cid)
                    return

    def _close(self,e):
        if self.current and self.current.grip_operation_id==e.operation_id:return
        b=e.changes['binding']
        if not b or b!=self.world.bindings.get(e.operation_id) or b.get('owner_acb')!=self.key:
            self._finish('unbound_closure')
            return
        c=self.current
        if (not c or c.phase!='PREPARING' or c.plan_operation_id!=b['plan_operation']
                or c.grasp_candidate_id!=b['candidate']):
            self._prepare(e,b['plan_operation'],b['candidate'])
            c=self.current
        frames=self.world.frames
        step=e.observed_step
        close=frames[step]
        if (close['operation_id']!=e.operation_id or b['handle']!=c.source_resource_handle
                or b['grip_operation']!=e.operation_id):
            raise ValueError('missing_measured_closure')
        while step>=0 and frames[step]['operation_id']==e.operation_id:step-=1
        if step<0 or frames[step]['operation_id']!=b['contact_operation']:
            raise ValueError('foreign_contact')
        c.contact=frames[step]
        while step>=0 and frames[step]['operation_id']==b['contact_operation']:step-=1
        before=frames.get(step)
        if not before or not self._own(before) or not self._own(close) or not self._own(c.contact):
            raise ValueError('unowned_grasp_frames')
        c.window.before,c.window.close=before,close
        c.grip_operation_id=e.operation_id
        c.closure=e.changes['receipt']
        c.window.openings.append([close['step'],close.get('gripper_opening')])
        c.phase='MONITORING'
        c.latest_device_step=close['step']
        c.evidence_version+=1
        self.plans.clear()
        self.log('closed',c,observed_step=close['step'],before=before['artifact_id'],close=close['artifact_id'])

    def _own(self,f):
        return (f['episode_id']==self.world.episode and
                self.world._motion_owners.get(f.get('operation_id'))==self.key)

    def _event(self,e):
        kind,d,step=e.event_type,e.changes,e.observed_step
        c=self.current
        if kind=='episode.ended':
            self._finish(d['reason'])
            self.plans.clear()
            return
        if e.episode_id!=self.world.episode or (c and e.device_instance!=c.device_instance):return
        if d.get('epoch') and d['epoch']!=self.lease[1]:return
        if kind=='grasp.planned':
            if c and c.phase=='PREPARING':self._finish('new_plan')
            with self.store.connection() as db:
                row=db.execute('SELECT body FROM native_operations WHERE id=? AND acb=?',(e.operation_id,self.key)).fetchone()
            if row:
                self.plans[e.operation_id]=[{k:a.get(k) for k in ('candidate_id','position_m','approach_m',
                    'orientation_xyzw')} for a in json.loads(row[0])['result'].get('candidates',[]) if a.get('candidate_id')]
            return
        if kind=='gripper.closed':
            self._close(e)
            return
        if kind=='gripper.released':
            self._finish('released')
            return
        if kind=='operation.completed' and d['capability']=='robot.move_tip' and (not c or c.phase=='PREPARING'):
            if d['state']=='succeeded':self._select(e)
            return
        if not c or c.phase!='MONITORING':return
        if (kind=='operation.started' and d['capability']=='robot.set_gripper'
                and d['receipt'].get('target_opening')==0 and e.operation_id!=c.grip_operation_id):
            self._finish('new_closure_started')
            return
        if kind=='gripper.release.started':
            c.releasing=True
            if self.timer:self.timer.cancel();self.timer=None
            if self.job and not self.job.done():self.job.cancel()
            self.log('release_started',c,operation_id=e.operation_id)
            return
        if c.releasing:
            if kind=='operation.completed' and d['capability']=='robot.set_gripper':
                if not d['receipt'].get('target_reached'):self._finish('release_unconfirmed')
            return
        w=c.window
        if kind=='operation.started' and d['capability']=='robot.move_tip' and not c.inspection_id:
            c.inspection_id=e.operation_id
        elif kind=='operation.completed' and e.operation_id==c.inspection_id:
            if (not c.last_request_pose and w.latest and w.latest['operation_id']==e.operation_id
                    and d['state']=='succeeded' and d['receipt'].get('command_completed')
                    and w.latest['tcp_position_m'][2]>w.close['tcp_position_m'][2]):
                if self.config.mode=='exceptions':
                    # Reference the settled lift, not the still closing fingers.
                    c.reliable_opening=w.latest.get('gripper_opening')
                else:
                    self._trigger(c,{'initial_lift'},step)
        elif kind=='device.state.updated' and step>c.latest_device_step:
            frame=self.world.frames[step]
            if not self._own(frame):return
            c.latest_device_step=step
            w.openings.append([step,d.get('gripper_opening')])
            # Preserve measured anomalies even if this particular RGB frame is unavailable.
            reasons=self.config.reasons(c,frame) if c.last_request_pose else set()
            if (self.config.mode=='exceptions' and not c.last_request_pose
                    and c.reliable_opening is not None and frame.get('gripper_opening') is not None
                    and abs(frame['gripper_opening']-c.reliable_opening)+1e-12>=self.config.gripper_change_trigger):
                reasons.add('gripper_opening_changed')
            if reasons:
                c.evidence_version+=1
                self._trigger(c,reasons,step)
        elif kind=='observation.frame.ready' and step>w.close['step']:
            f=self.world.frames[step]
            if (not self._own(f) or f['camera_id']!=w.close['camera_id'] or f['artifact_id']!=e.resource_refs[0]
                    or (w.latest and (w.latest['step']>=step or w.latest['artifact_id']==f['artifact_id']))):
                return
            if not self.world.frame_available(f):
                self.log('unavailable_rgb',c,observed_step=step)
                return
            if w.latest:w.intermediate.append(w.latest)
            w.latest=f
            c.evidence_version+=1
            if self.config.mode=='shadow':
                self._enqueue(c,'depth',step)
            lift=f['tcp_position_m'][2]-w.close['tcp_position_m'][2]
            reasons=set() if c.last_request_pose else (
                {'initial_lift'} if lift+1e-12>=self.config.initial_lift_m else set())
            self._trigger(c,reasons,step)
        elif kind=='object.observation.updated' and step>=w.close['step']:
            if self.world.canonical(d['object_id'])!=self.world.canonical(c.target_object_id):return
            if step<=c.latest_observed_step or step>c.latest_device_step:return
            conflict=d['status']=='identity_uncertain'
            if not d['track_valid'] and not conflict:return
            if d['visible'] and not conflict and d['last_seen_step']!=step:return
            old=w.visibility
            w.visibility=dict(previous=old.get('current'),current=None if conflict else d['visible'],
                identity_uncertain=conflict,step=step,session_id=d['session_id'],track_id=d['track_id'])
            c.latest_observed_step=step
            c.evidence_version+=1
            if not conflict and d['visible'] and len(e.resource_refs)>1:
                rec=self.world.resources.get(e.resource_refs[1])
                frame=self.world.frames[step]
                if (rec and rec.step==step and rec.session_id==self.world.session_id and
                        rec.artifact==frame['artifact_id'] and self._own(frame)
                        and self.world.canonical(rec.producer_object)==self.world.canonical(c.target_object_id)):
                    track=(d['session_id'],d['track_id'])
                    motion=[a-b for a,b in zip(frame['tcp_position_m'],w.close['tcp_position_m'])]
                    if (step>w.close['step'] and d['status']=='observed' and d['track_valid']
                            and e.resource_refs[0]==rec.artifact and self._linked(c,rec,track)
                            and max(motion[2],math.hypot(*motion[:2]))+1e-12>=self.config.initial_lift_m):
                        self._enqueue(c,'empty',step,(frame,rec,track))
                    sample=(frame,rec.cloud)
                    if not w.cloud_anchor:w.cloud_anchor=sample
                    else:self._enqueue(c,'relative',step,sample)
            reasons=set()
            if ((c.last_request_pose and step>c.last_request_pose['step']) or
                    (self.config.mode=='exceptions' and not c.last_request_pose and step>w.close['step'])):
                if conflict:reasons.add('identity_conflict')
                elif old.get('current') is False and d['visible'] and c.status=='UNKNOWN':
                    reasons.add('visibility_recovered')
            self._trigger(c,reasons,step)
        elif kind=='retention.updated' and d['grip']==c.grip_operation_id:
            if ((d['status']=='SUSPECTED_LOSS' or (d['status']=='LOST' and self.config.mode=='shadow'))
                    and (step>c.last_request_pose['step'] if c.last_request_pose else self.config.mode=='exceptions')):
                c.evidence_version+=1
                self._trigger(c,{'suspected_loss'},step)

    def _linked(self,c,record,track):
        world=self.world
        source=world.resources.get(c.source_resource_handle)
        return (source and source.episode==c.episode_id and source.step<=c.window.before['step']
            and not world.error and world.bindings.get(c.grip_operation_id,{}).get('handle')==source.handle
            and record.episode==c.episode_id and record.source=='stream'
            and record.session_id==world.session_id==track[0] and track[0] is not None
            and world.registry.get((c.episode_id,*track))==record.producer_object
            and world.canonical(record.producer_object)==world.canonical(source.producer_object)
            and (not source.session_id or (source.session_id==record.session_id
                 and source.producer_object==record.producer_object)))

    def _check_empty(self,c,sample,value):
        frame,record,track=sample
        step=frame['step']
        window=c.window.empty_window
        if window and (window[-1]['step']!=step-1 or window[-1]['track']!=track):
            window.clear()
        if (not self._valid(c) or not self._linked(c,record,track)
                or not value.get('on_support') or not value.get('separated')):
            window.clear()
            return
        # A falling object may come to rest beside its original footprint.
        # Require the same four closed-jaw samples as the empty-hand reset,
        # plus a stationary, linked surface entirely clear of the fingers.
        opening=value.get('opening')
        close=c.closure.get('opening')
        collapsed=(close is not None and (close>.05 or 0<=close<.005)
                   and opening is not None and 0<=opening<.005)
        if not value['at_source'] and not collapsed:
            window.clear()
            return
        window.append(dict(step=step,track=track,artifact=record.artifact,handle=record.handle,
                           original=value['at_source'],empty=collapsed,center=value['observed_center_m']))
        del window[:-4]
        value['consecutive']=len(window)
        if len(window)>=3 and all(m['original'] for m in window[-3:]):
            window=window[-3:]
            reason,event='target_remains_at_source_while_gripper_separated','grasp_failed'
        elif len(window)==4 and all(m['empty'] and math.dist(m['center'],window[0]['center'])<=value['tolerance_m']
                                    for m in window):
            if close>.05:
                reason,event='target_resting_clear_of_collapsed_gripper','payload_lost'
            else:
                reason,event='target_resting_clear_of_empty_gripper','grasp_failed'
        else:
            return
        c.status='FAIL'
        c.phase='FAILED'
        c.pending_trigger_reasons.clear()
        refs=[c.source_resource_handle,c.window.close['artifact_id']]
        for m in window:refs.extend((m['artifact'],m['handle']))
        self._publish(c,VerificationEvent('verification.failed',self.key,c.episode_id,
            c.grasp_generation,c.grip_operation_id,step,value['evidence_version'],tuple(refs),
            None,None,'FAIL',reason,event),
            'physical_rule',[m['step'] for m in window])

    def _enqueue(self,c,kind,step,sample=None):
        future=asyncio.get_running_loop().create_future()
        if kind!='empty':getattr(c.window,kind)[step]=future
        self.measurements.put_nowait((c,kind,step,c.evidence_version,sample,future))

    async def _measure(self):
        # Single consumer bounds CPU concurrency. Model waiting never blocks this queue.
        while True:
            c,kind,step,version,sample,future=await self.measurements.get()
            try:
                if c.closed or (kind=='empty' and not self._valid(c)):
                    future.cancel()
                    continue
                w=c.window
                if kind=='depth':
                    f=self.world.frames[step]
                    prior=self.world.frames.get(step-1,{})
                    fingers=finger_evidence(c.closure,f.get('gripper_opening'),prior.get('gripper_opening'))
                    value=await asyncio.to_thread(depth_measurement,self.world.root/'var/data/photos',
                        w.before,f,c.contact,fingers)
                else:
                    res=self.kernel.catalog.get('robot.move_tip').metadata['physical_contract']['position_resolution_m']
                    if kind=='empty':
                        if w.grasp_geometry is None:
                            w.grasp_geometry=await asyncio.to_thread(_grasp_geometry,self.world,c)
                        value=await asyncio.to_thread(empty_measurement,self.world,w.grasp_geometry,*sample[:2],res)
                    else:
                        value=await asyncio.to_thread(relative_measurement,self.world,w.cloud_anchor,sample,res)
            except Exception as exc:
                value=dict(available=False,valid=False,missing_reason=str(exc))
            finally:
                self.measurements.task_done()
                if c.closed:future.cancel()
            if not future.done():
                value.update(evidence_version=version,observed_step=step)
                if kind=='empty':
                    self._check_empty(c,sample,value)
                    if (self.config.mode=='exceptions' and self._valid(c) and value.get('separated')
                            and not value.get('at_source') and step==self.world.latest_device_step):
                        self._trigger(c,{'suspected_loss'},step)
                future.set_result(value)
                self.log('measurement',c,measurement=kind,**value)

    def _trigger(self,c,reasons,step):
        if self.config.mode=='exceptions':
            reasons=reasons & {'suspected_loss','identity_conflict','gripper_opening_changed'}
        if reasons & {'gripper_opening_changed','suspected_loss','identity_conflict'}:
            c.last_anomaly_version=c.evidence_version
        c.pending_trigger_reasons.update(reasons)
        self.log('evidence',c,observed_step=step,visibility=c.window.visibility,
                 frame_ref=self.world.frames[step]['artifact_id'],opening=self.world.frames[step].get('gripper_opening'),
                 in_flight=c.pending_model_request,reasons=sorted(reasons),
                 decision='pending' if c.pending_trigger_reasons else 'no_material_change')
        self._schedule()

    def _schedule(self):
        c=self.current
        if not c or not c.pending_trigger_reasons or not self._valid(c):return
        if self.job and not self.job.done():return
        if c.status=='PASS':
            c.pending_trigger_reasons.difference_update(('visibility_recovered','tcp_pose_changed','initial_lift'))
        w=c.window
        if not c.pending_trigger_reasons or not w.latest or w.latest['step']<c.latest_device_step:return
        if (c.evidence_version<=c.last_requested_evidence_version or
            (c.last_request_pose and w.latest['step']<=c.last_request_pose['step'])):return
        if c.model_call_count>=self.config.max_calls_per_grasp:
            self._budget(c)
            return
        if self.last_sent is not None:
            wait=self.config.min_request_interval_s-(self.clock()-self.last_sent)
            if wait>0:
                if not self.timer:
                    self.timer=asyncio.get_running_loop().call_later(wait,self._wake)
                    self.log('deferred',c,delay_s=wait,reasons=sorted(c.pending_trigger_reasons))
                return
        if self.timer:self.timer.cancel();self.timer=None
        if w.latest['step'] not in w.depth:
            self._enqueue(c,'depth',w.latest['step'])
        # Freeze inputs before handing off. Never dereference "latest" from a future callback.
        current=w.latest
        t,r,g=pose_delta(current,c.last_request_pose)
        frames=[f for f in w.images() if self.world.frame_available(f)]
        if not frames or frames[-1]['step']!=current['step']:return
        request=dict(request_id=uuid4().hex,model_operation_id=None,trigger_reasons=sorted(c.pending_trigger_reasons),
            previous_status=c.status,previous_request_step=(c.last_request_pose or {}).get('step'),
            current_request_step=current['step'],translation_since_last_request_m=t,
            rotation_since_last_request_deg=r,gripper_opening_change=g,
            visibility_changed='visibility_recovered' in c.pending_trigger_reasons,
            evidence_version=c.evidence_version,frame_refs=[f['artifact_id'] for f in frames],
            measurement_refs=[f['operation_id'] for f in frames],request_created_at=time.time(),
            model_started_at=None,model_finished_at=None,queue_wait_ms=None,inference_latency_ms=None,
            model_status='UNKNOWN',model_reason=None,evidence_steps=[],token_usage=None,discarded=False,
            discard_reason=None,model_call_count=c.model_call_count+1)
        package=dict(target=dict(name=c.target_name,object_id=c.target_object_id),monitor_events=FAILURES,
            phase='inspection' if c.inspection_id==current['operation_id'] else 'subsequent_motion',
            trigger=request['trigger_reasons'],frames=frames,visibility=dict(w.visibility) or
                dict(current=None,step=None,missing_reason='no_matching_stream_observation'),
            previous_verification=c.previous_model_result,
            motion=dict(actual_lift_mm=1000*(current['tcp_position_m'][2]-w.close['tcp_position_m'][2]),
                translation_since_last_request_mm=1000*t if t is not None else None,rotation_since_last_request_deg=r),
            gripper=dict(after_close=w.close.get('gripper_opening'),current=current.get('gripper_opening'),
                opening_history=list(w.openings),change_since_close=current['gripper_opening']-w.close['gripper_opening']
                if None not in (current.get('gripper_opening'),w.close.get('gripper_opening')) else None,
                missing_reason='feedback_unavailable' if any(x is None for _,x in w.openings) else None))
        c.pending_trigger_reasons.clear()
        c.pending_model_request=request['request_id']
        c.last_requested_evidence_version=c.evidence_version
        c.last_request_pose=w.previous_request=current
        self.job=asyncio.create_task(self._request(c,request,package,w.depth[current['step']],w.relative.get(current['step'])))
        self.job.add_done_callback(self._settled)

    def _wake(self):
        self.timer=None
        self._schedule()

    def _settled(self,job):
        if self.job is job:self.job=None
        if not job.cancelled() and job.exception():
            self.log('request_error',self.current,error=str(job.exception()))
        self._schedule()

    async def _infer(self,c,req,messages):
        row=self.store.read(self.key)
        owner=self.kernel.acbs.agent.owner(row,'verification_shadow',call=req['request_id'],causes=[c.grip_operation_id])
        owner.update(episode_id=c.episode_id,grip_operation_id=c.grip_operation_id,context_id=c.context_id,
                     context_until=req['request_created_at'])
        timeout=self.config.request_timeout_s
        token=identity.set(dict(verifying_evidence=True))
        try:
            key=self.models.start(messages,row['conversation_id'],json_mode=True,purpose='planning',
                owner=owner,options={'timeout':timeout})['id']
        finally:
            identity.reset(token)
        req['model_operation_id']=key
        model=self.models.requests[key]
        job=model['job']
        try:
            # Include admission time even though native evidence transport has no queue timeout.
            done,_=await asyncio.wait([job],timeout=timeout)
            if not done:raise asyncio.TimeoutError('verification_deadline')
        finally:
            if not job.done():self.models.cancel(key)
            await asyncio.gather(job,return_exceptions=True)
            result=model.get('result') or {}
            req.update(model_started_at=model.get('started_at'),model_finished_at=model.get('finished_at'),
                token_usage=result.get('usage'),scheduler_state=model.get('state'))
            for name,field_name in [('queue_wait_ms','queue_wait_s'),('inference_latency_ms','running_s')]:
                if model.get(field_name) is not None:req[name]=1000*model[field_name]
        if model.get('state')!='succeeded':
            raise ValueError((model.get('error') or {}).get('code','model_unavailable'))
        return result

    async def _request(self,c,req,package,depth,relative):
        try:
            package['depth_occupancy']=await asyncio.shield(depth)
            package['relative_motion']=await asyncio.shield(relative) if relative else dict(
                available=False,match_ratio=None,relative_displacement_m=None,points=None,
                missing_reason='no_synchronous_linked_cloud_pair')
            if not self._valid(c):
                raise asyncio.CancelledError()
            parts=[dict(type='text',text=json.dumps(package,allow_nan=False,separators=(',',':')))]
            parts.extend(dict(type='image_artifact',artifact_id=ref) for ref in req['frame_refs'])
            messages=[dict(role='system',content=PROMPT),dict(role='user',content=parts)]
            req['input']=package
            self.last_sent=c.last_request_at=self.clock()
            c.model_call_count+=1
            reply=await self._infer(c,req,messages)
            verdict=parse_result(reply,{f['step'] for f in package['frames']})
            if self.config.mode=='exceptions' and verdict['status']=='FAIL':
                step=req['current_request_step']
                live=self.world.retention(self.key,c.grip_operation_id)
                # A model cannot veto a newer grip observation or overrule
                # measured co-motion. The three-frame physical rule runs independently.
                if (step!=self.world.latest_device_step or step not in verdict['evidence_steps']
                        or not live or live.get('last_processed_step')!=step
                        or live.get('monitor_status')=='CONSISTENT'
                        or package['visibility'].get('identity_uncertain')):
                    req['discard_reason']='unconfirmed_or_superseded_visual_failure'
                    req['discarded']=True
            req.update(model_status=verdict['status'],model_reason=verdict['reason'],
                failure_type=verdict['event'],evidence_steps=verdict['evidence_steps'])
        except asyncio.CancelledError:
            req.update(discarded=True,discard_reason='context_closed_or_cancelled')
            raise
        except Exception as exc:
            req.update(model_reason=str(exc) or type(exc).__name__,service_error=True)
        finally:
            c.pending_model_request=None
            if not self._valid(c):
                req.update(discarded=True,discard_reason='stale_context_or_lease')
            elif req['model_status']=='PASS' and c.last_anomaly_version>req['evidence_version']:
                req.update(discarded=True,discard_reason='newer_conflicting_evidence')
            req.update(pending_reasons=sorted(c.pending_trigger_reasons),finished_at=time.time())
            self.log('request',c,**req)
        c.last_completed_request=req
        if req['discarded']:return
        c.previous_model_result=dict(status=req['model_status'],reason=req['model_reason'],
                                     evidence_steps=req['evidence_steps'])
        if req.get('service_error'):
            self._emit(c,req,'verification.unavailable')
        else:
            c.status=req['model_status']
            if c.status=='FAIL':
                c.phase='FAILED'
                c.pending_trigger_reasons.clear()
                self._emit(c,req,'verification.failed')
            else:
                if c.status=='PASS':
                    c.reliable_opening=c.last_request_pose.get('gripper_opening')
                self._emit(c,req,'verification.updated')
        if c.model_call_count>=self.config.max_calls_per_grasp and c.status!='FAIL':
            self._budget(c)

    def _budget(self,c):
        if c.budget_reported or not c.last_completed_request:return
        c.budget_reported=True
        self._emit(c,c.last_completed_request,'verification.budget_exhausted')

    def _emit(self,c,req,kind):
        event=VerificationEvent(kind,self.key,c.episode_id,c.grasp_generation,c.grip_operation_id,
            req['current_request_step'],req['evidence_version'],tuple(req['frame_refs']),req['request_id'],
            req['model_operation_id'],req['model_status'],req['model_reason'],req.get('failure_type'))
        self._publish(c,event,'vlm',req.get('evidence_steps',[]))

    def _publish(self,c,event,source,steps):
        kind=event.event_type
        if kind=='verification.failed' and c.failure_event:return
        data=dict(asdict(event),source=source,event=event.failure_type,evidence_steps=steps)
        if kind=='verification.failed':
            from uuid import uuid4
            data['event_id']=uuid4().hex
        if not self.journal(kind,dict(c.binding(),**data)):return
        if kind=='verification.failed':
            c.failure_event=data
            prior=self.world.retention(self.key,c.grip_operation_id)
        data.update(published_at=time.time(),device_step_at_publication=self.world.latest_device_step)
        self.world.emit(kind,owner=self.key,operation=event.model_operation_id,step=event.observed_step,
                        refs=event.evidence_refs,verification=data)
        if kind=='verification.failed':
            held=self.world.retention(self.key,c.grip_operation_id)
            data['kernel_accepted']=bool(held and held is not prior and held['monitor_status']=='LOST'
                and held['status']=='FAIL' and held['observed_step']==event.observed_step
                and held['evidence_refs']==list(event.evidence_refs))
        if data.get('kernel_accepted'):
            from agentic.kernel.services.physical_evidence import register_failure
            data['recovery_from']=register_failure(self.world,self.key,c.grip_operation_id,event=data)
        self.log(kind,c,**data)

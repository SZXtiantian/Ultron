"""Read installed extensions through scheduled capabilities from the live catalog."""
from functools import partial
from pathlib import Path
import re,asyncio
from agentic.execution.apps import Apps, direct_directories
from agentic.execution.app_config import ID
from agentic.kernel.catalog import Capability, arguments
from agentic.kernel.identity import identity
from agentic.sdk.client import SDK
from agentic.sdk.contracts import obj
from agentic.sdk.errors import AgenticError
from agentic.sdk.schema import validate


_TEXT = {'type': 'string', 'minLength': 1, 'maxLength': 2048}
_PIXEL = {'type': 'array', 'items': {'type': 'integer', 'minimum': 0}}
_TARGET = obj({
    'name': _TEXT,
    'pixel': {**_PIXEL, 'minItems': 2, 'maxItems': 2, 'description': 'Image pixel [x,y], origin top left.'},
    'bounds': {**_PIXEL, 'minItems': 4, 'maxItems': 4,
               'description': 'Measured region [left,top,right,bottom] containing the contact pixel.'},
}, ('name', 'pixel', 'bounds'), extra=True)
_BIND_INPUT = obj({
    'artifact_id': _TEXT,
    'targets': {'type': 'array', 'minItems': 1, 'maxItems': 16, 'items': _TARGET},
    'method': {'type':'string','enum':['auto','geometry','vlm']},
}, ('artifact_id', 'targets'))
from agentic.sdk.spatial import VERIFY_INPUT as _VERIFY_INPUT


def text_arg(value):
    return isinstance(value,str) and len(value)<=2048


async def _occupancy_conflict(world,row,oid,metrics,result):
    """A nonempty region cannot identify a tracked target that rose during lift."""
    if (result.get('status')!='FAIL' or result.get('reason')!='source_still_occupied'
            or (metrics.get('opening_after_lift') or 0)<=.05):
        return False
    await world.require_current(row,'payload_held')
    before=world.measurement(oid,metrics['before_artifact_id'])
    after=world.measurement(oid)
    if (not before or not after or after['observation_id']!=metrics['after_artifact_id']
            or before['canonical_object_id']!=oid or after['canonical_object_id']!=oid):
        return False
    resolution=world.kernel.catalog.get('robot.move_tip').metadata['physical_contract']['position_resolution_m']
    return after['center_m'][2]-before['center_m'][2]>2*resolution


def _visual_result(reply,held):
    """A broken verifier response is not a physical observation."""
    import json
    if not isinstance(reply,dict):raise ValueError('invalid_verifier_response')
    if reply.get('finish_reason') in ('length','max_tokens','max_output_tokens'):
        raise ValueError('truncated_verifier_response')
    content=reply.get('content')
    if not isinstance(content,str) or not content.strip():
        raise ValueError('empty_verifier_response')
    try:parsed=json.loads(content)
    except ValueError as exc:raise ValueError('invalid_verifier_response') from exc
    if (not isinstance(parsed,dict) or parsed.get('verdict') not in ('yes','no','unknown')
            or not isinstance(parsed.get('observation'),str) or not parsed['observation'].strip()):
        raise ValueError('invalid_verifier_response')
    return parsed


def observation_segment(history, attempt, grip_id, *, world=None):
    """Only the next non-release waypoint of the exact, previously checked loaded route."""
    from agentic.kernel.services.physical_evidence import measured_attempt, _matching_contacts
    record=measured_attempt(history,grip_id)
    if not record:return
    subject=world.canonical(record['object_id']) if world else record['object_id']
    if not subject or subject!=attempt['object_id']:return
    if attempt['inspection']['operation_id']!=attempt['current_pose']['operation_id']:return
    if any(v['status']=='FAIL' for v in attempt['earlier_verifications']):return
    plan=next(o['result'] for o in history if o['id']==record['plan_operation'])
    route=plan.get('operation_plan') or {}
    if (route.get('trajectory_check')!='sampled_urdf_depth' or route.get('candidate_id')!=record['candidate']
            or route.get('observation_id')!=attempt['source_region']['artifact_id']):return
    inspection=route['inspection']
    pose=attempt['current_pose']
    if not pose.get('target_reached') or pose.get('target_position_m')!=inspection['position_m']:return
    motion=next(o for o in history if o['id']==pose['operation_id'])
    if not _matching_contacts([inspection],motion):return
    return route.get('clearance') or route.get('transit')


class AppTransport:
    def __init__(self,kernel,owner,app_id,parent):
        self.kernel,self.owner,self.app_id,self.parent=kernel,owner,app_id,parent

    async def request(self,method,**payload):
        key=self.owner['acb_id']
        scheduler=self.kernel.scheduler
        tasks=self.kernel.tasks
        if method=='catalog':
            owner={**self.owner,'causal_operation_ids':[self.parent]}
            ident=scheduler.submit(key,'capability.search',{},owner=owner,app_call=self.app_id)
            await scheduler.events[ident].wait()
            op=scheduler.get(key,ident)
            if op['state']!='succeeded':raise AgenticError(**op['error'])
            return self.kernel.catalog.describe()
        if method=='submit':
            cap=scheduler.catalog.get(payload['capability'])
            direct=tasks.records.get(key)
            if direct is not None:
                from agentic.execution.acb.reconciliation import READ_ONLY
                marker=self.kernel.config.root/'var/data/acb/managed'/direct['conversation_id']/direct['request_id']
                if marker.is_file() and (cap.name=='llm.chat' or marker.read_text()=='observe' and cap.name not in READ_ONLY):
                    raise AgenticError('acb_contract','Capability outside the historical execution scope')
            scope=payload.get('scope')
            if scope:
                tasks.scope_status(key,scope)
                required={c.name for c in cap.usage(cap.validate(payload['params'])).resources
                          if c.name.startswith(('robot.','mock.'))}
                if not required<=scheduler.resources.scopes.get(scope,frozenset()):
                    raise AgenticError('resource_scope','Operation exceeds App scope')
            owner={**self.owner,'causal_operation_ids':[self.parent,*payload.get('after',[])]}
            return {'id':scheduler.submit(key,cap.name,payload['params'],owner=owner,
                        after=payload.get('after',()),timeout=payload.get('timeout'),scope=scope,
                        source_node=owner.get('node_id'),app_call=self.app_id)}
        if method=='operation':
            op=scheduler.get(key,payload['id'])
            if self.parent not in op['owner'].get('causal_operation_ids',[]):
                raise AgenticError('unauthorized','Operation belongs to a different App invocation')
            return op
        if method=='begin_scope' and payload['app_id']==self.app_id:
            return await tasks.begin_scope(key,self.app_id,payload['scope_name'],native=self.owner if self.owner.get('agent_epoch') else None)
        if method=='scope_status':
            return tasks.scope_status(key,payload['scope_id'])
        if method=='end_scope':
            return await tasks.end_scope(key,payload['scope_id'])
        raise AgenticError('unauthorized','Unsupported App transport method')


def _region_match(world, owner, frame, target):
    """Read only live stream resources. A planner box is not an instance mask."""
    import numpy as np
    x,y=target['pixel']
    l,t,r,b=target['bounds']
    step=world.latest_device_step
    scores=[]
    if world.error or world.latest_perception_step!=step:
        return None,scores
    current=set(world.current_instances(frame))
    eligible=[]
    for obj in world.objects.values():
        key=(obj.get('instance') or {}).get('instance_id')
        track=obj.get('track_id')
        if (key not in current or track is None or obj.get('session_id')!=world.session_id
                or obj['category'].casefold()!=target['name']):continue
        record,info=world.resource(obj['resource_handle'],owner)
        if (record.artifact!=frame or record.instance!=key or record.step!=step
                or record.session_id!=world.session_id or info['name'].casefold()!=target['name']
                or world.registry.get((world.episode,world.session_id,track))!=record.producer_object):
            continue
        mask=world._array(frame,info['mask_ref'],mask=True)
        if not (0<=l<x<r<mask.shape[1] and 0<=t<y<b<mask.shape[0]):
            raise ValueError('invalid_target_region')
        ys,xs=np.nonzero(mask)
        area=len(xs)
        if not area:continue
        inside=int(mask[t:b+1,l:r+1].sum())
        box=(r-l+1)*(b-t+1)
        reason=None
        if not mask[y,x]:reason='seed_outside_mask'
        elif inside<max(24,.5*area):reason='insufficient_mask_coverage'
        score=dict(track_id=track,object_id=info['object_id'],instance_id=key,
                   mask_coverage=inside/area,bbox_coverage=inside/box,
                   mask_bbox_iou=inside/(area+box-inside),
                   center_distance_px=float(np.hypot(xs.mean()-x,ys.mean()-y)),reason=reason)
        scores.append(score)
        if not reason:eligible.append((info,score))
    # Never resolve overlapping masks by enumeration order or the last free ID.
    if len(eligible)==1:
        info,s=eligible[0]
        if not any(other['reason']=='insufficient_mask_coverage' and
                   other['mask_bbox_iou']>=s['mask_bbox_iou'] and
                   other['center_distance_px']<=s['center_distance_px'] for other in scores):
            return dict(info,world_state_hit=True,segmentation_backend='sam3_video',
                        sam3_inferences=0,track_id=s['track_id']),scores
    for _,s in eligible:s['reason']='ambiguous_region'
    return None,scores


def _bind_region(kernel,owner,episode,frame,region,category,scores,result,expected):
    """Commit the one-to-one name claim atomically, including concurrent tool calls."""
    from agentic.kernel.services.physical_evidence import recovery_book
    world=kernel.world
    world.refresh()
    alias=region['name'].strip().casefold()
    meta=dict(episode_id=episode,requested_region=region,semantic_category=category,
              match_candidates=scores,sam3_inferences=result.get('sam3_inferences',0))
    if alias!=category:meta['planner_alias']=region['name']
    if world.episode!=episode or world.robot.get('artifact_id')!=frame:
        return dict(meta,status='UNKNOWN',reason='scene_changed_since_observation')
    if result.get('status')!='PASS':return dict(result,**meta)
    oid=world.canonical(result['object_id'])
    if expected and world.canonical(expected)!=oid:
        return dict(meta,status='UNKNOWN',reason='target_identity_conflict')
    if result.get('world_state_hit'):
        if world.error or result['instance_id'] not in world.current_instances(frame):
            return dict(meta,status='UNKNOWN',reason='stale_stream_instance')
        meta['track_id']=next(s['track_id'] for s in scores if s['instance_id']==result['instance_id'])
    if alias!=category:
        with kernel.acbs.store.edit(owner) as (_,row):
            claims=recovery_book(row,episode).setdefault('instance_aliases',{})
            for other,known in claims.items():
                if (alias==other)!=(world.canonical(known)==oid):
                    return dict(meta,status='UNKNOWN',reason='planner_alias_conflict',
                                conflicting_alias=other,conflicting_object_id=known)
            claims[alias]=oid
    return dict(result,canonical_object_id=oid,**meta)


class Discovery:
    def __init__(self,kernel):
        self.kernel=kernel
        self.delegations={}
        self.root=kernel.config.root
        self.catalog=kernel.catalog
        self.sam3=None
        self.graspgenx=None
        python=kernel.config.vision.get('geometry_python')
        if python:
            from agentic.kernel.services.physical_evidence import compare,PerceptionWorker
            if kernel.config.vision.get('graspgenx_root'):
                model_root=Path(kernel.config.vision['graspgenx_root'])
                self.graspgenx=PerceptionWorker(str(model_root/'venv/bin/python'),model_root,self.root,'graspgenx')
            if kernel.config.vision.get('sam3_root'):
                self.sam3=PerceptionWorker(python,kernel.config.vision['sam3_root'],self.root)
            from agentic.kernel.requests import ResourceClaim,ResourceUsage
            gpu=(ResourceClaim("compute.gpu.local","capacity"),)
            def perception_usage(name,params):
                if name=="grasp.plan":
                    accelerated=params.get("backend",kernel.config.vision.get("grasp_backend"))=="graspgenx"
                else:
                    accelerated=name in ("perception.compare_instance","perception.locate","geometry.spatial_relation") and params.get("backend",kernel.config.vision.get("instance_segmenter"))=="sam3"
                if name=='perception.compare_instance' and (params.get('target') or {}).get('_inspection'):
                    accelerated=False
                return ResourceUsage(gpu if accelerated else ())
            async def compare_instance(**params):
                if params.get('target',{}).get('observation_segment'):
                    params['_urdf']=kernel.config.vision.get('kinematics_urdf')
                return await compare(kernel,python,params)
            positions={'type':'array','minItems':2,'maxItems':2,'items':{
                       'type':'array','minItems':3,'maxItems':3,'items':{'type':'number'}}}
            schema=obj({'before':_TEXT,'after':_TEXT,'target':_TARGET,'positions':positions},('before','target'))
            self.catalog.register(Capability('perception.compare_instance',
                      'Segment a named observed region; compare paired calibrated RGB-D artifacts with a measured translation.',
                      gpu,compare_instance,partial(validate,schema=schema),queue='perception',kind='query',
                      resource_resolver=partial(perception_usage,'perception.compare_instance'),
                      metadata={'input_schema':schema,'parameters':list(schema['properties'])}))
            if kernel.config.robot.get('backend')=='ladder':
                from agentic.sdk.spatial import CONTRACTS
                for name,contract in CONTRACTS.items():
                    schema=contract.input_schema
                    description=contract.description
                    if name=='grasp.plan' and kernel.config.vision.get('grasp_backend_locked',False):
                        installed=kernel.config.vision.get('grasp_backend','geometry')
                        schema={**schema,'properties':{**schema['properties'],'backend':{'type':'string','enum':[installed]}}}
                        description+=f' This deployment binds grasp.plan to {installed}. The backend parameter is optional.'
                    async def geometric(_name=name,_output=contract.output,**params):
                        op=kernel.scheduler.operations[identity.get()['operation_id']]
                        frame=params.get('before')
                        if _name=='grasp.plan' and not frame and kernel.world:
                            frame=await self.current_camera(op)
                            params['before']=frame
                        if not frame:raise AgenticError('arguments','Expected a current camera artifact')
                        with kernel.acbs.store.connection() as db:
                            import json
                            raw=db.execute('SELECT operation FROM native_artifacts WHERE acb=? AND id=?',
                                           (op.task_id,frame)).fetchone()
                            if not raw:raise AgenticError('evidence','Expected a camera frame owned by this task')
                            photo=json.loads(db.execute('SELECT body FROM native_operations WHERE id=?',(raw[0],)).fetchone()[0])
                            if not (photo.get('result') or {}).get('image_available'):
                                raise AgenticError('evidence','Expected a camera image')
                            # The camera binding and the actuator share the same simulated scene in this deployment.
                            changed=db.execute("SELECT 1 FROM native_operations WHERE json_extract(body,'$.kind')='command' AND json_extract(body,'$.started_at')>=? LIMIT 1",(photo['started_at'],)).fetchone()
                        if changed:return dict(status='UNKNOWN',reason='scene_changed_since_observation')
                        world=kernel.world
                        stream_instances=[]
                        region=None
                        scores=[]
                        if world:
                            world.refresh()
                            if world.robot.get('artifact_id')!=frame:
                                return dict(status='UNKNOWN',reason='scene_changed_since_observation')
                            if _name=='grasp.plan':
                                if not (params.get('destination_id') or params.get('destination_object_id')):
                                    return dict(status='UNKNOWN',reason='destination_required_for_checked_transfer',candidates=[])
                                problem=world.plan_inputs(params)
                                if problem:return problem
                            if _name=='perception.locate':
                                from agentic.kernel.services.physical_evidence import semantic_category,reserve_recovery_model
                                if params.get('target') and not params.get('confirm_stationary'):
                                    region=params['target']
                                    episode=world.episode
                                    category=semantic_category(region['name'])
                                    params['target']=dict(region,name=category)
                                    world.add_categories([category])
                                    if params.get('backend')!='grabcut':
                                        try:hit,scores=_region_match(world,op.task_id,frame,params['target'])
                                        except (KeyError,OSError,ValueError) as exc:
                                            return dict(status='UNKNOWN',reason=str(exc),sam3_inferences=0)
                                        if hit:
                                            return _output(_bind_region(kernel,op.task_id,episode,frame,region,category,scores,hit,params.get('object_id')))
                                elif not params.get('confirm_stationary') and 'backend' not in params:
                                    stream_instances=world.current_instances(frame)
                        elif _name=='grasp.plan':
                            if not params.get('instance_id') or params.get('object_id') or params.get('destination_object_id'):
                                return dict(status='UNKNOWN',reason='world_identity_unavailable')
                        tracks=[]
                        if _name in ('geometry.spatial_relation','perception.locate'):
                            from agentic.kernel.services.physical_evidence import transport_receipts
                            history=kernel.acbs.agent.history(op.task_id)
                            with kernel.acbs.store.connection() as db:
                                foreign=db.execute("SELECT MAX(json_extract(body,'$.started_at')) FROM native_operations WHERE acb!=? AND json_extract(body,'$.kind')='command' AND json_extract(body,'$.started_at')<=?",(op.task_id,photo['started_at'])).fetchone()[0]
                            for previous in reversed(history):
                                if previous['capability']=='perception.locate' and previous['state']=='succeeded':
                                    item=previous['result']
                                    if (region and item.get('episode_id')==episode and not params.get('object_id')
                                            and item.get('supplement_frame')==frame and item.get('requested_region')==region
                                            and item.get('supplement_backend')==params.get('backend','default')
                                            and item.get('match_candidates')==scores):
                                        if item.get('status')=='UNKNOWN':
                                            return dict(item,sam3_inferences=0,reused_observation=True)
                                        measurement=world.measurement(item.get('object_id'))
                                        if measurement and measurement['instance_id']==item.get('instance_id'):
                                            world.resource(measurement['resource_handle'],op.task_id)
                                            return _output(dict(item,sam3_inferences=0,reused_observation=True))
                                    if item.get('status')=='PASS' and item.get('observation_id'):
                                        track={k:item.get(k) for k in ('observation_id','instance_id','object_id','name')}
                                        carry=transport_receipts(history,previous,photo['started_at'],foreign)
                                        if carry:track['carry']=carry
                                        tracks.append(track)
                        feedback={}
                        if scores:feedback['_supplement_instances']=scores
                        if world and _name=='geometry.spatial_relation':
                            release=world.plate_receipt(op.task_id,world.resolve_id(params['instance_id']),
                                                        world.resolve_id(params['destination_id']))
                            if release:
                                feedback['_plate_release']=release
                        rejected=[]
                        if _name=='grasp.plan':
                            from agentic.kernel.services.physical_evidence import (
                                unsuccessful_grasps,recovery_feedback,accepted_feedback,reserve_recovery_model)
                            journal=kernel.acbs.agent.history(op.task_id)
                            row=kernel.acbs.store.read(op.task_id)
                            accepted=accepted_feedback(row,world.episode) if world else []
                            rejected=unsuccessful_grasps(journal,accepted)
                            event_id=params.get('recovery_from')
                            target=world.resolve_id(params['instance_id']) if world else None
                            book=row.get('grasp_recovery',{})
                            active=book.get('active') if world and book.get('episode')==world.episode else None
                            if world and book.get('episode')==world.episode:
                                if target in book.get('blocked',{}):
                                    return dict(status='UNKNOWN',reason=book['blocked'][target])
                                if target in book.get('completed',{}):
                                    return dict(status='UNKNOWN',reason='completed_subgoal')
                            if active:
                                if (active['stage']!='plan' or event_id!=active['ref'] or active['target']!=target
                                        or op.owner.get('source')!='local_retreat'):
                                    return dict(status='UNKNOWN',reason='recovery_already_claimed')
                            elif event_id and any(f['ref']==event_id for f in accepted):
                                return dict(status='UNKNOWN',reason='recovery_already_consumed')
                            if not event_id and not accepted:
                                current=next((o['result'] for o in reversed(journal) if o['capability']=='perception.locate' and
                                    (o.get('result') or {}).get('observation_id')==frame and params['instance_id'] in
                                    (o['result'].get('instance_id'),o['result'].get('object_id')) and o['result'].get('status')=='PASS'),{})
                                if world and not current:current=world.measurement(params['instance_id']) or {}
                                event_id=next((r['operation_id'] for r in reversed(rejected) if current.get('object_id') and
                                               r.get('object_id')==current['object_id'] and r['reason']=='confirmed_empty_or_lost'),None)
                            if event_id:
                                with kernel.acbs.store.connection() as db:
                                    foreign=db.execute("SELECT MAX(json_extract(body,'$.started_at')) FROM native_operations WHERE acb!=? AND json_extract(body,'$.kind')='command' AND json_extract(body,'$.started_at')<=?",(op.task_id,photo['started_at'])).fetchone()[0]
                                event=recovery_feedback(journal,event_id,params['instance_id'],photo['started_at'],foreign,frame,
                                    accepted=accepted,target=target)
                                if event['status']!='PASS' and params.get('recovery_from'):return event
                                if event['status']=='PASS':
                                    feedback['_feedback_operation']=event_id
                                    if event.get('measured_recovery_pose'):feedback['_measured_recovery_pose']=event['measured_recovery_pose']
                                    rejected=event['rejected']
                                    if active:
                                        rejected=[dict(r,object_id=world.measurement(target)['object_id']) for r in rejected]
                                    if params.get('recovery_from') and op.scope_id:
                                        from agentic.kernel.services.physical_evidence import local_retry_context
                                        cached=local_retry_context(journal,event_id,params,op.scope_id,photo['started_at'],foreign)
                                        if cached:feedback['_fast']=cached
                                else:rejected=[]
                        if world and _name in ('grasp.plan','placement.plan') and params.get('destination_id'):
                            ref=world.plate_reference(op.task_id,params['destination_id'])
                            if ref:feedback['_plate_reference']=ref
                        if _name=='placement.plan' and world:
                            try:
                                feedback['_held']=world.remaining_inputs(op.task_id,params)
                            except ValueError as exc:
                                return dict(status='UNKNOWN',reason=str(exc))
                        async def calculate():
                            timeout=None
                            if world and (_name=='grasp.plan' or (_name=='perception.locate' and not stream_instances
                                    and params.get('backend','sam3')=='sam3')):
                                with kernel.acbs.store.edit(op.task_id) as (db,parent):
                                    timeout=reserve_recovery_model(kernel.acbs.store,db,parent,world.episode,op.id,_name)
                            pending=compare(kernel,python,dict(operation=_name,_tracks=tracks,
                                _stream_instances=stream_instances,_rejected=rejected,**feedback,
                                _urdf=kernel.config.vision.get('kinematics_urdf'),**params))
                            return _output(await asyncio.wait_for(pending,timeout))
                        if _name=='grasp.plan' and world:
                            return await world.planned(op,dict(**params,**feedback,_rejected=rejected),calculate)
                        reply=await calculate()
                        if region:
                            result=_bind_region(kernel,op.task_id,episode,frame,region,category,scores,reply,params.get('object_id'))
                            if not params.get('object_id'):
                                result.update(supplement_frame=frame,supplement_backend=params.get('backend','default'))
                            return _output(result)
                        if _name=='placement.plan' and world and reply.get('status')=='PASS':
                            world.refresh()
                            try:
                                if world.remaining_inputs(op.task_id,params)!=feedback['_held']:
                                    return dict(status='UNKNOWN',reason='grip_changed_during_planning')
                            except ValueError as exc:
                                return dict(status='UNKNOWN',reason=str(exc))
                        return reply
                    meta={'input_schema':schema,'parameters':list(schema['properties']),'output_schema':contract.output_schema,
                          'timeout_s':contract.timeout_s}
                    self.catalog.register(Capability(name,description,gpu if name in ('grasp.plan','perception.locate','geometry.spatial_relation') else (),geometric,partial(validate,schema=schema),
                                                     resource_resolver=partial(perception_usage,name),
                                                     queue='perception',kind='query',metadata=meta))
        if python and kernel.config.robot.get('backend')=='ladder':
            self.catalog.register(Capability('evidence.terminal_frame',
                'Read final public RGB after device disconnect. Optional view=sequence includes up to three public frames from the last command, left to right. Use the last panel for the final goal.',
                (),self.terminal_frame,arguments(optional={'view':lambda s:s in ('final','sequence')}),queue='perception',kind='artifact',
                metadata={'parameters':['view'],'input_schema':{'type':'object','properties':{'view':{'enum':['final','sequence']}},'additionalProperties':False}}))
        for name,handler,validator in (
            ('capability.search',self.search,arguments(optional={'query':text_arg})),
            ('capability.describe',self.describe,arguments({'name':text_arg})),
            ('evidence.bind_targets',self.bind_targets,partial(validate,schema=_BIND_INPUT)),
            ('evidence.verify',self.verify,partial(validate,schema=_VERIFY_INPUT)),
            ('operation.read',self.read_operation,arguments({'id':text_arg})),
            ('experience.search',self.search_experience,arguments({'query':text_arg})),
            ('skill.search',self.search_skills,arguments(optional={'query':text_arg})),
            ('skill.load',self.load_skill,arguments({'id':text_arg}, {'kind':text_arg})),
        ):
            import inspect
            signature=inspect.signature(handler)
            metadata={'parameters':list(signature.parameters)}
            if isinstance(validator, partial) and validator.func is validate:
                metadata['input_schema']=validator.keywords['schema']
            self.catalog.register(Capability(name,handler.__doc__,(),handler,validator,kind='query',
                                            metadata=metadata))
        self.refresh()
        # Static syscall ABI already bound by this Kernel. Accessing the immutable
        # bootstrap descriptor performs no device I/O or extension discovery.
        self.abi={}
        for c in self.catalog.describe():
            if 'input_schema' not in c:
                if 'parameters' in c:
                    self.abi[c['name']]=dict(arguments=c['parameters'],description=c['description'])
                continue
            output=c.get('output_schema',{})
            variants=output.get('oneOf',[output])
            backend=kernel.config.robot.get('backend','mock')
            active=[v for v in variants if v.get('properties',{}).get('backend',{}).get('const')==backend] or variants
            fields={k:v.get('type','value') for var in active for k,v in var.get('properties',{}).items()}
            args=c['input_schema'].get('properties',{})
            self.abi[c['name']]=dict(arguments={k:v if ('items' in v or 'properties' in v or 'enum' in v)
                                                else v.get('type','value') for k,v in args.items()},
                                     required=c['input_schema'].get('required',[]),returns=fields,
                                     description=c['description'],physical_contract=c.get('physical_contract'))

    def refresh(self):
        installed=[] if self.kernel.config.robot.get('backend')=='ladder' else Apps(self.root,None).catalog()
        import hashlib
        current={'app.'+m['id'] for m in installed}
        for name in list(self.catalog.capabilities):
            if name.startswith('app.') and name not in current:self.catalog.capabilities.pop(name)
        for meta in installed:
            name='app.'+meta['id']
            directory=self.root/'apps'/meta['id']
            digest=hashlib.sha256()
            for p in sorted([*directory.glob('*.py'), directory/'app.toml']):
                digest.update(p.name.encode())
                digest.update(p.read_bytes())
            version=digest.hexdigest()
            old=self.catalog.capabilities.get(name)
            if old and old.metadata['implementation_sha256']==version:continue
            if old:self.catalog.capabilities.pop(name)
            def bind(app_id):
                async def run(**params):
                    caller=identity.get()
                    op=self.kernel.scheduler.operations[caller['operation_id']]
                    from agentic.config import new_token
                    from agentic.kernel.processes import run as isolated
                    secret=new_token()
                    transport=AppTransport(self.kernel,op.owner,app_id,op.id)
                    self.delegations[op.id]=(secret,transport)
                    try:
                        direct=self.kernel.tasks.records.get(op.task_id)
                        def started(process):
                            if direct is not None:
                                direct['pid']=process.pid
                                self.kernel.tasks.save(direct)
                        report=await isolated(self.kernel.config,self.kernel.tasks.endpoint,
                             {'id':op.id,'secret':secret},None,started,(direct or {}).get('_configurations'),
                             app={'id':app_id,'params':params})
                    finally:
                        self.delegations.pop(op.id,None)
                    if not report['ok']:
                        raise AgenticError(**report['error'])
                    result=report['result']
                    if direct is not None:
                        direct.setdefault('_receipts',[]).extend(report['receipts'])
                    if op.owner.get('agent_epoch') and report['receipts'] and not result.get('effect_verified'):
                        raise AgenticError('effect_unconfirmed','App did not verify its effect',{'receipt':report['receipts'][-1]})
                    return result
                return run
            accept=lambda v:True
            self.catalog.register(Capability(name,meta.get('description',meta['id']),(),bind(meta['id']),
                    arguments({k:accept for k in meta['parameters']},{k:accept for k in meta.get('optional_parameters',[])}),
                    metadata={'manifest':meta,'parameters':[*meta['parameters'],*meta.get('optional_parameters',[])],
                              'version':meta.get('execution',{}).get('version',version),
                              'implementation_sha256':version}))
        return installed

    async def search(self,query=''):
        """Find installed SDK capabilities and Apps by name or description."""
        self.refresh()
        import re
        terms=set(re.findall(r'\w+',query.casefold()))-{'a','an','the','and','or','on','to','of'}
        results=[]
        for c in self.catalog.describe():
            words=set(re.findall(r'[^\W_]+',str((c['name'],c['description'],c['queue'])).casefold()))
            score=len(terms & words)
            desc={k:c[k] for k in ('name','description','queue')}
            schema=c.get('input_schema',{})
            desc['arguments']={k:{f:v[f] for f in ('type','enum','default','description') if f in v}
                               for k,v in schema.get('properties',{}).items()}
            desc['required']=schema.get('required',[])
            output=c.get('output_schema',{})
            desc['result_fields']={k:v.get('type',v.get('const','value')) for variant in output.get('oneOf',[output])
                                   for k,v in variant.get('properties',{}).items()}
            results.append((score,desc))
        results.sort(key=lambda r:(-r[0],r[1]['name']))
        hits=[d for score,d in results if score]
        return hits or [d for _,d in results]

    async def describe(self,name):
        """Read the bound capability's input, output, resources and execution contract."""
        apps=self.refresh()
        desc=self.catalog.get(name).describe()
        if name.startswith('app.'):
            desc['manifest']=next(a for a in apps if 'app.'+a['id']==name)
        return desc

    async def current_camera(self,parent):
        """A current, caller-owned observation or an authorized passive snapshot."""
        world=self.kernel.world
        world.refresh()
        agent=self.kernel.acbs.agent
        fid=world.robot.get('artifact_id')
        if fid:
            for op in reversed(agent.history(parent.task_id)):
                if op['kind']=='command' and op.get('started_at'):break
                if (op['capability']=='robot.snapshot' and op['state']=='succeeded'
                        and op['result'].get('artifact_id')==fid):return fid
        row=self.kernel.acbs.store.read(parent.task_id)
        owner={**parent.owner,'call_id':parent.id,'causal_operation_ids':[parent.id]}
        result=await agent.call(row,owner,'robot.snapshot',{})
        world.refresh()
        return result['artifact_id']

    async def terminal_frame(self,view='final'):
        import asyncio,json,time,uuid
        from agentic.kernel.services.physical_evidence import offline_environment
        parent=self.kernel.scheduler.operations[identity.get()['operation_id']]
        ticket=self.root/'var/data/terminal-camera.json'
        def unknown(reason):return dict(status='UNKNOWN',reason=reason)
        if not ticket.is_file():return unknown('terminal_camera_unavailable')
        record=json.loads(ticket.read_bytes())
        if record.get('acb')!=parent.task_id:return unknown('terminal_camera_unavailable')
        history=self.kernel.acbs.agent.history(parent.task_id)
        commands=[o for o in history if o['kind']=='command' and o.get('started_at')]
        if not commands or commands[-1]['id']!=record['operation']:return unknown('terminal_command_ownership_changed')
        episode=self.root.parent/'runs'/record['episode']
        if episode.resolve().parent!=(self.root.parent/'runs').resolve():return unknown('invalid_episode')
        video=episode/'terminal-camera.mp4'
        if not video.is_file() and (self.root/'var/run/ladder-device.sock').exists() and not (episode/'finish').exists():
            return unknown('live_device_use_snapshot')
        for _ in range(60):
            if video.is_file():break
            if (episode/'finish').exists():return unknown('terminal_frame_unavailable')
            await asyncio.sleep(.25)
        if not video.is_file() or video.is_symlink():return unknown('terminal_frame_unavailable')
        frame=uuid.uuid4().hex
        folder=self.root/'var/data/photos'/frame
        folder.mkdir(mode=0o700)
        worker=Path(__file__).resolve().parents[2]/'adapters/offline_worker.py'
        proc=await asyncio.create_subprocess_exec(self.kernel.config.vision['geometry_python'],str(worker),'terminal_camera.py',
             str(video),str(folder),str(record['before']),view,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL,env=offline_environment())
        try:
            raw,_=await proc.communicate()
        finally:
            if proc.returncode is None:proc.kill();await proc.wait()
        if proc.returncode or json.loads(ticket.read_bytes())!=record:return unknown('terminal_frame_unconfirmed')
        details=json.loads(raw)
        metadata=folder/'metadata.json'
        result=dict(status='PASS',simulated=True,image_available=True,artifact_id=frame,image_path=str(folder/'frame.jpg'),
                    metadata_path=str(metadata),topic='main',frame_id='main',encoding='jpeg',requested_at=time.time(),
                    captured_between=[record['issued_at'],video.stat().st_mtime],source_operation_id=record['operation'],
                    terminal=True,available_views=['final','sequence'],**details)
        result['acquired_at']=video.stat().st_mtime
        metadata.write_text(json.dumps(result))
        return result

    async def read_operation(self,id):
        """Retrieve an owned persisted operation's outcome and structured data."""
        key=identity.get()['source']
        import json
        with self.kernel.acbs.store.connection() as db:
            record=db.execute('SELECT body FROM native_operations WHERE acb=? AND id=?',(key,id)).fetchone()
        if not record:raise AgenticError('not_found','No such operation in this ACB')
        return json.loads(record[0])

    async def search_experience(self,query):
        """Retrieve experience records in the current task scope."""
        return await self.kernel.acbs.memory.retrieve_experience(query,'TASK',acb_id=identity.get()['source'])

    def skill_files(self):
        for kind in ('sdk','app'):
            for folder in direct_directories(self.root/'skills'/kind):
                path=folder/'SKILL.md'
                if not ID.fullmatch(folder.name) or path.is_symlink() or not path.is_file():
                    raise AgenticError('skill','Invalid installed Skill')
                yield kind,folder.name,path

    async def search_skills(self,query=''):
        """List installed Skill identifiers. The content is loaded only on request."""
        entries=[{'kind':kind,'id':name} for kind,name,_ in self.skill_files()]
        terms=query.casefold().split()
        hits=[s for s in entries if any(t in s['id'].casefold() for t in terms)]
        return hits or entries

    async def load_skill(self,id,kind=None):
        """Read an installed Skill's instructions."""
        matches=[(k,p) for k,name,p in self.skill_files() if name==id and (not kind or k==kind)]
        if len(matches)!=1:raise AgenticError('skill','Missing or ambiguous Skill ID')
        k,p=matches[0]
        if p.stat().st_size>65536:raise AgenticError('skill','Skill exceeds 64 KiB')
        return {'kind':k,'id':id,'content':p.read_text(encoding='utf-8-sig')}

    def retention_reference(self, key, history, photo):
        """Find a pre-grip reference and measured inspection motion on the same device."""
        observed_at = photo['started_at']
        for op in reversed(history):
            if op['state'] != 'succeeded' or not op.get('finished_at') or op['finished_at'] > observed_at:
                continue
            cap = self.catalog.capabilities.get(op['capability'])
            contract = (cap.metadata or {}).get('physical_contract', {}) if cap else {}
            if contract.get('role') != 'cartesian':
                continue
            grip_id = self.kernel.effects.grip_operation(key, contract['device'])
            grip = next((g for g in history if g['id'] == grip_id), None)
            if not grip or grip['state'] != 'succeeded' or grip['finished_at'] > op['started_at']:
                continue
            ladder = contract['device'] == 'ladder'
            if not op['result'].get('command_completed' if ladder else 'target_reached'):
                return None
            if contract.get('visual_retention_requires_inspection'):
                previous = next((p for p in reversed(history) if p['capability']==op['capability']
                                 and p['state']=='succeeded' and p['finished_at']<=grip['started_at']
                                 and 'position_m' in (p.get('result') or {})),None)
                axis = contract['inspection_axis']
                if previous is None or not op['result'].get('position_m'):
                    return None
                if not ladder and op['result']['position_m'][axis] <= (
                        previous['result']['position_m'][axis] + contract['position_resolution_m']):
                    return None
                if ladder:
                    lift = next((m for m in history if m['capability'] == op['capability']
                                 and m['state'] == 'succeeded' and grip['finished_at'] <= m['started_at']
                                 and m['finished_at'] <= observed_at), None)
                    if not lift or not lift['result'].get('command_completed') or not (
                            lift['result']['position_m'][axis] > previous['result']['position_m'][axis]):
                        return None
            for frame in reversed(history):
                if (frame['capability'] == photo['capability'] and frame['state'] == 'succeeded'
                        and frame['finished_at'] <= grip['started_at']
                        and frame['result'].get('image_available')
                        and frame['result'].get('frame_id') == photo['result'].get('frame_id')):
                    return frame, grip, op
        return None

    async def verify(self,observation_id=None,artifact_id=None,predicate=None,effect=None,target=None,
                     before_artifact_id=None,grip_operation_id=None,pose_operation_id=None,
                     binding_operation_id=None,methods=None,instance_id=None,destination_id=None,position_m=None,
                     object_id=None,destination_object_id=None):
        """Verify the full current goal with artifact_id alone, including an owned terminal image. A custom predicate checks that predicate only. Returns PASS, FAIL or UNKNOWN, method and evidence IDs. For tracked effects supply object_id and effect. Use destination_object_id for support. The Kernel binds camera and command receipts automatically. Omit methods for automatic sensor, calibrated tracking and optional VLM evidence."""
        from agentic.kernel.services.physical_evidence import binding_for, sensor_verdict
        import json
        from agentic.execution.acb.planning import message
        caller=identity.get()
        parent=self.kernel.scheduler.operations[caller['operation_id']]
        row=self.kernel.acbs.store.read(parent.task_id)
        agent=self.kernel.acbs.agent
        world=self.kernel.world
        recovery=row.get('grasp_recovery',{}).get('active')
        if world and effect=='payload_held' and recovery and recovery['stage']!='retry':
            raise AgenticError('precondition_failed','Failure already confirmed',dict(recovery_from=recovery['ref']))
        if world and effect in ('payload_held','supported_by','inside') and not (artifact_id or observation_id):
            artifact_id=await self.current_camera(parent)
        history=[o for o in agent.history(parent.task_id)
                 if not (o['capability']=='robot.move_tip' and (o.get('result') or {}).get('reused'))]
        if world:
            world.refresh()
            if world.frames:
                history=[o for o in history if (o.get('started_at') or 0)>=world.frames[0]['timestamp']]
        photo=next((o for o in reversed(history) if o['id']==observation_id or (artifact_id and isinstance(o.get('result'),dict) and o['result'].get('artifact_id')==artifact_id and o['result'].get('image_available'))),None)
        checks=[]
        receipt_context={}
        next_view=None
        ladder=self.kernel.config.robot.get("backend")=="ladder"
        dense = ladder and effect == 'payload_held'
        if dense:
            receipt_context.update(verification_algorithm='depth_occupancy_v2', vlm_calls=0,
                count_before=None, count_after=None, occupancy_ratio=None, object_gone=None,
                unavailable_source_rays=None, possible_occupancy_ratio=None, dense_raw_gone=None,
                dense_raw_status='UNKNOWN', depth_status='UNKNOWN', depth_evidence_valid=False,
                fingers_stopped_on_something=None)
        active_grip_id=grip_operation_id
        refs=[photo['id']] if photo else []
        artifacts=[photo['result']['artifact_id']] if photo and isinstance(photo.get('result'),dict) and photo['result'].get('image_available') else []
        def answer(status,reason,method):
            if (status=='PASS' or effect=='payload_held') and photo and ladder:
                with self.kernel.acbs.store.connection() as db:
                    newer=db.execute("SELECT 1 FROM native_operations WHERE json_extract(body,'$.kind')='command' "
                        "AND json_extract(body,'$.capability') LIKE 'robot.%' "
                        "AND COALESCE(json_extract(body,'$.result.reused'),0)=0 AND json_extract(body,'$.started_at')>=? LIMIT 1",
                        (photo['started_at'],)).fetchone()
                if newer:status,reason='UNKNOWN','scene_changed_during_verification'
            if status=='PASS' and effect=='payload_held':
                import time
                if not self.kernel.effects.confirm_retention(parent.task_id,photo['id'],photo['started_at'],time.time(),active_grip_id):
                    status,reason='UNKNOWN','grip_or_scene_changed'
            if effect=='payload_held' and status!='PASS' and (not ladder or 'grip_context' in receipt_context):
                waypoint=next_view if (dense and status=='UNKNOWN' and reason!='scene_changed_during_verification') else None
                possible_other = (dense and status=='FAIL' and
                                  receipt_context.get('opening_after_lift') != 0.)
                if possible_other:
                    receipt_context['release_blocked']='possible_other_payload'
                saved=self.kernel.effects.invalidate_retention(parent.task_id,active_grip_id,
                    uncertain=ladder and (status=='UNKNOWN' or possible_other), observed_at=photo['started_at'] if photo else None,
                    observation_waypoint=waypoint)
                if saved:receipt_context['observation_waypoint']=waypoint
            hints = {'referenced_grip_not_observed':'obtain_measured_inspection_and_post_motion_frame',
                     'inspection_motion_missing':'obtain_measured_inspection_and_post_motion_frame',
                     'named_binding_unavailable':'bind_target_instance',
                     'stale_observation':'acquire_current_frame','owned_image_unavailable':'acquire_current_frame',
                     'budget':'review_available_verification_methods',
                     'appearance_ambiguous':'change_view_or_segment_again'}
            missing=[c['reason'] for c in checks if c['status']=='UNKNOWN']
            actionable=next((hints[r] for r in [reason,*missing] if r in hints),'change_view_or_verification_method')
            attempt={}
            if effect=='payload_held' and active_grip_id and (not ladder or 'grip_context' in receipt_context):
                from agentic.kernel.services.physical_evidence import measured_attempt
                record=measured_attempt(history,active_grip_id)
                if record:attempt['grasp_attempt']=dict(record,after=list(artifacts),verification_operation=parent.id)
            if ladder and effect=='payload_held':
                receipt_context.setdefault('observation_waypoint',None)
                receipt_context.update(grip_operation_id=active_grip_id,
                    candidate_id=attempt.get('grasp_attempt',{}).get('candidate'),
                    verification_stage='initial_grasp_verification_passed' if status=='PASS'
                                       else 'initial_grasp_verification_blocked')
                if status=='PASS' and receipt_context.get('target_reached') is False:
                    receipt_context['requires_remaining_plan']=True
                if status=='UNKNOWN':
                    current=world.retention(parent.task_id,active_grip_id) if world and active_grip_id else None
                    if current and world._carrying(current):
                        receipt_context['verification_stage']='initial_grasp_verification_pending'
                        pose=next((o['result'] for o in history if o['id']==world.robot.get('operation_id')),None)
                        if pose and pose.get('target_reached') is False:
                            receipt_context['requires_remaining_plan']=True
                            actionable='recheck_with_placement.plan'
                        else:
                            actionable='keep_closed_follow_checked_route'
                    else:
                        actionable='use_checked_observation_waypoint' if receipt_context.get('observation_waypoint') else 'need_new_physical_evidence'
            return dict(**attempt,**receipt_context,verified=status=='PASS',status=status,reason=reason,method=method,checks=checks,
                        acquired_at=photo['started_at'] if photo else None,
                        missing_evidence=missing or ([reason] if status=='UNKNOWN' else []),
                        supplement=actionable if status=='UNKNOWN' else None,
                        verdict={'PASS':'yes','FAIL':'no','UNKNOWN':'unknown'}[status],effect=effect,
                        goal=predicate or row['current_goal'],target=target,observation=reason,
                        source_operation_id=photo['id'] if photo else None,source_operation_ids=list(dict.fromkeys(refs)),
                        artifact_ids=list(dict.fromkeys(artifacts)))
        if object_id or destination_object_id:
            if not world or not world.episode:
                return answer('UNKNOWN','world_identity_unavailable','provenance')
            for stable,alias in ((object_id,instance_id),(destination_object_id,destination_id)):
                if stable and (world.resolve_id(stable)!=world.canonical(stable) or (alias and world.resolve_id(alias)!=world.canonical(stable))):
                    return answer('UNKNOWN','unresolved_or_conflicting_identity','provenance')
            object_id=world.canonical(object_id)
            destination_object_id=world.canonical(destination_object_id)
            instance_id=object_id or instance_id
            destination_id=destination_object_id or destination_id
            if object_id and not target:target=world.objects[object_id]['category']
        if effect=='tip_at':
            import math
            if position_m is None:raise AgenticError('arguments','tip_at requires base-frame position_m')
            cap=self.catalog.capabilities.get('robot.arm_pose')
            if not cap or self.kernel.config.robot.get('backend')!='ladder':
                return answer('UNKNOWN','tip_measurement_unavailable','sensor')
            owner={**parent.owner,'call_id':parent.id,'causal_operation_ids':[parent.id]}
            measured=await agent.call(row,owner,cap.name,{})
            source=next(o for o in reversed(agent.history(parent.task_id)) if o['owner']==owner)
            refs.append(source['id'])
            predicate='Measured tip at base XYZ '+str(position_m)+' m'
            if measured.get('frame_id')!='base':
                return answer('UNKNOWN','unexpected_pose_frame','sensor')
            error=math.dist(measured['position_m'],position_m)
            result=answer('PASS' if error<.005 else 'FAIL','measured_tcp_distance','sensor')
            result.update(source_operation_id=source['id'],acquired_at=source['finished_at'],
                          translation_error_m=error,position_m=measured['position_m'])
            return result
        if not artifacts or photo['state']!='succeeded':
            return answer('UNKNOWN','owned_image_unavailable','provenance')
        if (observation_id and photo['id']!=observation_id) or (artifact_id and artifact_id not in artifacts):
            return answer('UNKNOWN','conflicting_observation_references','provenance')
        if world and world.frames and not photo['result'].get('terminal') and artifacts[0]!=world.robot['artifact_id']:
            return answer('UNKNOWN','stale_observation','provenance')
        if any(o['kind']=='command' and o['started_at'] and o['started_at']>=photo['started_at'] for o in history):
            return answer('UNKNOWN','stale_observation','provenance')
        frames = [photo]
        causes = [parent.id, photo['id']]
        context = {}
        if effect in ('supported_by','inside'):
            from agentic.kernel.services.physical_evidence import support_reference
            source=support_reference(history,instance_id,target,binding_operation_id,world=world)
            destination=support_reference(history,destination_id,None,world=world)
            if source and destination:
                canonical=world.canonical if world else lambda key:key
                receipt_context.update(object_id=canonical(source['result'].get('object_id')),
                                       destination_object_id=canonical(destination['result'].get('object_id')))
                previous=next((o for o in reversed(history) if o['capability']=='evidence.verify'
                    and o['state']=='succeeded' and o['result'].get('effect')==effect
                    and o['result'].get('source_operation_id')==photo['id']
                    and o['result'].get('method')=='vlm' and o['result'].get('object_id')==receipt_context['object_id']
                    and o['result'].get('destination_object_id')==receipt_context['destination_object_id']),None)
                if previous and (not methods or 'vlm' in methods):
                    refs.append(previous['id'])
                    checks.extend(previous['result']['checks'])
                    return answer(previous['result']['status'],previous['result']['reason'],'reused')
            release=world.plate_receipt(parent.task_id,receipt_context.get('object_id'),
                                        receipt_context.get('destination_object_id')) if world and effect=='supported_by' else None
            if release:
                from agentic.kernel.services.physical_evidence import _matching_contacts
                refs.append(release['operation'])
                opened=next((j for j,o in enumerate(history) if o['id']==release['operation']),None)
                retreat=next((o for o in history[opened+1:] if o['kind']=='command' and o.get('started_at')),
                             None) if opened is not None else None
                if (not release['open_confirmed'] or world.latest_device_step<=release['step']
                        or not retreat or retreat['capability']!='robot.move_tip' or retreat['state']!='succeeded'
                        or not ((retreat.get('result') or {}).get('plate_retreat_of')==release['operation']
                                or _matching_contacts([release['retreat']],retreat))):
                    return answer('UNKNOWN','awaiting_measured_plate_retreat','sensor')
                refs.append(retreat['id'])
            if source and not instance_id:instance_id=source['result']['instance_id']
            # Support is a current scene relation, independent of how the object arrived.
            actual=dict(status='UNKNOWN',reason='missing_current_instance_pair')
            if effect=='supported_by' and instance_id and destination_id and (methods is None or 'geometry' in methods):
                if world:
                    current=world.measurement(instance_id)
                    support_now=world.measurement(destination_id)
                    if current:instance_id=current['instance_id']
                    if support_now:destination_id=support_now['instance_id']
                owner={**parent.owner,'call_id':parent.id,'causal_operation_ids':list(causes)}
                try:
                    actual=await agent.call(row,owner,'geometry.spatial_relation',
                                            dict(before=artifacts[0],instance_id=instance_id,destination_id=destination_id))
                except AgenticError as exc:
                    actual=dict(status='UNKNOWN',reason=exc.code)
                refs.extend(o['id'] for o in agent.history(parent.task_id) if o['owner']==owner)
                checks.append({'method':'geometry',**actual})
            target=actual.get('source_name') or (source['result']['name'] if source else target)
            support=actual.get('destination_name') or (destination['result']['name'] if destination else None)
            if not support and destination_id and not re.fullmatch('[0-9a-f]{32}',destination_id):
                support=destination_id
            if target and support:predicate=f'{target} {effect.replace("_"," ")} {support}'
            if release and actual.get('status')!='FAIL' and actual.get('plate_separated') is not True:
                return answer('UNKNOWN',actual['reason'],'geometry')
            if actual.get('status') in ('PASS','FAIL'):
                return answer(actual['status'],actual['reason'],'geometry')
            if methods is not None and 'vlm' not in methods:
                return answer('UNKNOWN',actual['reason'],'geometry')
            anchors=[]
            for role,record in (('target',source),('support',destination)):
                if not record:continue
                info=record['result']
                anchor=next((o for o in history if o['capability']=='robot.snapshot' and o['state']=='succeeded'
                             and o['result'].get('image_available') and o['result'].get('artifact_id')==info['observation_id']),None)
                if anchor:
                    if anchor not in frames:frames.insert(-1,anchor)
                    refs.extend([record['id'],anchor['id']])
                    artifacts.append(info['observation_id'])
                    anchors.append(dict(role=role,frame=info['observation_id'],name=info['name'],region=info.get('region')))
            causes=list(dict.fromkeys([parent.id,*refs]))
            context={'target':target,'support':support,'anchors':anchors,
                     'image_order':[f['result']['artifact_id'] for f in frames]}
            if not predicate:
                predicate=f'Judge only {effect} in this task. '+row['current_goal']
        if effect=='payload_held':
            target=target or instance_id
            if not target:raise AgenticError('arguments','Payload verification requires a target name or owned instance ID')
            predicate='The gripper visibly holds '+target+' clear of its support. If the support or fingers occlude the contact, return unknown.'
            reference = self.retention_reference(parent.task_id, history, photo)
            methods=methods or ['sensor','geometry','vlm']
            if reference is None:
                for cap in self.catalog.capabilities.values():
                    contract=(cap.metadata or {}).get('physical_contract',{})
                    if contract.get('role')!='aperture' or not contract.get('visual_retention_requires_inspection'):
                        continue
                    current_grip=self.kernel.effects.grip_operation(parent.task_id,contract['device'])
                    if current_grip:
                        active_grip_id=current_grip
                        refs.append(current_grip)
                        return answer('UNKNOWN','inspection_motion_missing','provenance')
            if not reference and (ladder or grip_operation_id or pose_operation_id or before_artifact_id or binding_operation_id):
                return answer('UNKNOWN','referenced_grip_not_observed','provenance')
            if reference:
                before, grip, measured = reference
                active_grip_id=grip['id']
                receipt_context['active_references']={'grip_operation_id':grip['id'],'pose_operation_id':measured['id'],
                                                      'before_artifact_id':before['result']['artifact_id']}
                if ((grip_operation_id and grip['id']!=grip_operation_id) or
                    (pose_operation_id and measured['id']!=pose_operation_id)):
                    return answer('UNKNOWN','receipt_does_not_match_active_grip','provenance')
                refs.extend([before['id'],grip['id'],measured['id']]);artifacts.append(before['result']['artifact_id'])
                contract=(self.catalog.get(grip['capability']).metadata or {})['physical_contract']
                prior=[o for o in history if o.get('finished_at') and o['finished_at']<=grip['started_at']]
                from agentic.kernel.services.physical_evidence import retention_binding, grip_context, measured_attempt
                pregrasp=next((o for o in reversed(prior) if o['capability']==photo['capability']
                    and o['state']=='succeeded' and o['result'].get('image_available')
                    and o['result'].get('frame_id')==photo['result'].get('frame_id')
                    and o['result'].get('artifact_id')==before_artifact_id),None)
                if before_artifact_id and not pregrasp:
                    return answer('UNKNOWN','owned_pregrasp_image_unavailable','provenance')
                binding=retention_binding(history,grip,target,before_artifact_id,binding_operation_id,instance_id,world=world)
                if binding:
                    if not before_artifact_id:
                        before_artifact_id=binding[1]['artifact_id']
                        pregrasp=next((o for o in prior if o['id']==binding[1]['source_operation_id']),None)
                    receipt_context['object_id']=binding[1].get('canonical_object_id',binding[1].get('object_id'))
                    if binding[1].get('resource_handle'):
                        receipt_context.update(resource_handle=binding[1]['resource_handle'],
                                               producer_object_id=binding[1]['object_id'])
                    receipt_context['active_references']['binding_operation_id']=binding[0]['id']
                from agentic.kernel.services.physical_evidence import locate_names
                named={o['result'].get('object_id') for o in prior if o['capability']=='perception.locate'
                       and (o.get('result') or {}).get('status')=='PASS' and o['result'].get('instance_id') and target.casefold() in locate_names(o['result'])}
                if not binding and (instance_id or re.fullmatch('[0-9a-f]{32}',target) or len(named)>1):
                    return answer('UNKNOWN','unresolved_target_identity','provenance')
                if ladder:
                    if not binding or not world:
                        return answer('UNKNOWN','unresolved_target_identity','provenance')
                    attempt_context=grip_context(history,binding,grip,measured,photo,target)
                    if not attempt_context:
                        return answer('UNKNOWN','incomplete_contact_or_gripper_receipt','provenance')
                    receipt_context['grip_context']=attempt_context
                    refs.extend([attempt_context['contact']['operation_id'],attempt_context['inspection']['operation_id']])
                    refs.extend(v['operation_id'] for v in attempt_context['earlier_verifications'])
                    if binding:
                        refs.extend([binding[0]['id'],binding[1]['source_operation_id']])
                        artifacts.append(binding[1]['artifact_id'])
                        receipt_context['identity_observation_id']=binding[1]['artifact_id']
                    if pregrasp:
                        refs.append(pregrasp['id'])
                        artifacts.append(before_artifact_id)
                    from agentic.kernel.services.physical_evidence import inspection_measurements
                    try:
                        metrics=inspection_measurements(world,parent.task_id,history,attempt_context,photo)
                    except (OSError, KeyError, TypeError, ValueError) as exc:
                        return answer('UNKNOWN',str(exc),'provenance')
                    receipt_context.update(metrics)
                    start=metrics['before_artifact_id']
                    frame=world.frames[metrics['before_step']]
                    refs.append(frame['operation_id'])
                    artifacts.append(start)
                    receipt_context['active_references']['before_artifact_id']=start
                    receipt_context['view_operations']=[frame['operation_id'],photo['id']]
                    view=[frame['camera_id'],metrics['after_step']]
                    receipt_context['inspection_view']=view
                    old=world.retention(parent.task_id,grip['id'])
                    if old and old['subject']!=receipt_context['object_id']:
                        return answer('UNKNOWN','conflicting_grasp_resource','provenance')
                    if old and old['monitor_status']=='LOST':
                        return answer('FAIL','confirmed_loss','sensor')
                    key=(world.episode,grip['id'],*view)
                    previous=next((o for o in reversed(history) if o['capability']=='evidence.verify'
                                   and o['state']=='succeeded' and o['result'].get('effect')=='payload_held'
                                   and o['result'].get('grip_operation_id')==grip['id']
                                   and o['result'].get('inspection_view')==view
                                   and (o['result'].get('vlm_calls') or o['result']['status']!='UNKNOWN')),None)
                    if previous:
                        cached=previous['result']
                        refs.append(previous['id'])
                        if (cached.get('object_id')!=receipt_context['object_id']
                                or cached.get('resource_handle')!=receipt_context.get('resource_handle')):
                            return answer('UNKNOWN','conflicting_grasp_resource','provenance')
                        receipt_context['prior_verification_id']=previous['id']
                        for check in cached.get('checks',[]):
                            if check.get('method')=='geometry':
                                receipt_context.update(check.get('measurements',{}))
                        if 'visual_assessment' in cached:
                            receipt_context['visual_assessment']=cached['visual_assessment']
                        if cached.get('service_error'):
                            receipt_context['service_error']=True
                            return answer('UNKNOWN','no_new_evidence_after_verifier_error','service_error')
                        checks.extend(cached['checks'])
                        next_view=cached.get('observation_waypoint')
                        return answer(cached['status'],cached['reason'],'reused')
                    source=binding[1]
                    name=source['name']
                    payload={k:source[k] for k in ('pixel','bounds','name','instance_id','object_id')}
                    payload['_inspection']=dict(source=source['artifact_id'],
                        supplemental_transport_check=bool(old and old.get('initial_verification_id')
                                                          and metrics['after_step']!=old['anchor_step']),
                        fingers_stopped_on_something=metrics['fingers_stopped_on_something'])
                    segment=observation_segment(history,attempt_context,grip['id'],world=world)
                    if segment:
                        payload['observation_segment']=dict(pose=attempt_context['current_pose'],waypoint=segment)
                    owner={**parent.owner,'call_id':parent.id,'causal_operation_ids':[parent.id,*refs]}
                    params=dict(before=start,after=metrics['after_artifact_id'],target=payload,
                                positions=[metrics['grasp_xyz_m'],attempt_context['inspection']['position_m']])
                    try:
                        result=await agent.call(row,owner,'perception.compare_instance',params)
                    except (AgenticError, ValueError) as exc:
                        return answer('UNKNOWN',str(exc),'provenance')
                    refs.extend(o['id'] for o in agent.history(parent.task_id) if o['owner']==owner)
                    checks.append(dict(method='geometry',**result))
                    values=result.get('measurements',{})
                    receipt_context.update(values)
                    if values.get('empty_segment_clear') is True:next_view=segment
                    try:
                        if await _occupancy_conflict(world,row,receipt_context['object_id'],metrics,result):
                            # Keep the raw depth verdict in checks. Resolve the conflict
                            # through the existing, once-per-view visual supplement.
                            result=dict(status='UNKNOWN',reason='target_rise_conflicts_with_occupancy')
                    except AgenticError as exc:
                        return answer('UNKNOWN',exc.code,'provenance')
                    if result['status']!='UNKNOWN':
                        return answer(result['status'],result['reason'],'geometry')
                    if 'vlm' not in methods:
                        return answer('UNKNOWN',result['reason'],'geometry')
                    # Keep the comparison diagnostics out of the visual supplement.
                    depth={k:values[k] for k in ('count_before','count_after','occupancy_ratio','object_gone',
                        'depth_evidence_valid','band_top_m','unavailable_source_rays','empty_segment_clear') if k in values}
                    context=dict(target=name,images_in_order=['before_descent','after_lift'],
                                 depth=depth,opening_after_close=metrics['opening_after_close'],
                                 opening_after_lift=metrics['opening_after_lift'])
                    causes.extend(dict.fromkeys(refs))
                    predicate='Determine whether the requested object is physically held by the gripper and lifted clear of its support.'
                if not ladder and 'sensor' in methods:
                    fields=contract.get('feedback_fields',{})
                    feedback={}
                    reader=contract.get('feedback_capability')
                    if fields and reader and not self.catalog.get(reader).motion:
                        owner={**parent.owner,'call_id':parent.id,'causal_operation_ids':[parent.id,grip['id'],measured['id']]}
                        try:feedback=await agent.call(row,owner,reader,{})
                        except AgenticError:feedback={}
                        refs.extend(o['id'] for o in agent.history(parent.task_id) if o['owner']==owner)
                    status,reason=sensor_verdict(feedback,fields,target)
                    checks.append(dict(method='sensor',status=status,reason=reason,receipt=grip['result']))
                    if status!='UNKNOWN':return answer(status,reason,'sensor')
                if not ladder and 'geometry' in methods and 'perception.compare_instance' in self.catalog.capabilities:
                    if binding:
                        bind,instance=binding
                        source=next((o for o in history if o['id']==instance['source_operation_id']),None)
                        pose=next((o for o in reversed(history) if o['capability']==measured['capability']
                                  and o['state']=='succeeded' and o['finished_at']<=grip['started_at']),None)
                        if source and pose and source['finished_at']<=grip['started_at']:
                            ref_ids=[source['id'],pose['id'],grip['id'],measured['id'],photo['id'],bind['id']]
                            refs.extend(ref_ids);artifacts.append(instance['artifact_id'])
                            params=dict(before=instance['artifact_id'],after=photo['result']['artifact_id'],
                                        target={k:instance[k] for k in ('pixel','bounds','name')},
                                        positions=[pose['result']['position_m'],measured['result']['position_m']])
                            owner={**parent.owner,'call_id':parent.id,'causal_operation_ids':[parent.id,*ref_ids]}
                            try: result=await agent.call(row,owner,'perception.compare_instance',params)
                            except (AgenticError,ValueError) as ex:result={'status':'UNKNOWN','reason':str(ex)}
                            refs.extend(o['id'] for o in agent.history(parent.task_id) if o['owner']==owner)
                            checks.append(dict(method='geometry',**result))
                            if result['status']!='UNKNOWN':return answer(result['status'],result['reason'],'geometry')
                    else:checks.append(dict(method='geometry',status='UNKNOWN',reason='named_binding_unavailable'))
                if not ladder:
                    frames.insert(0,before)
                    if binding:
                        anchor=next(o for o in prior if o['id']==binding[1]['source_operation_id'])
                        if anchor['id']!=before['id']:frames.insert(0,anchor)
                        refs.extend([binding[0]['id'],anchor['id']])
                        artifacts.append(binding[1]['artifact_id'])
                        context['reference_region']=binding[1]
                    if pregrasp and pregrasp not in frames:
                        frames.append(pregrasp)
                        frames.sort(key=lambda f:f['started_at'])
                    causes.extend(dict.fromkeys(refs))
        if photo and photo['result'].get('terminal') and photo['result'].get('view')=='sequence':
            if world and world.terminal_event(parent.task_id):
                terminal_op=photo['result']['source_operation_id']
                last=next((o for o in history if o['id']==terminal_op),None)
                if not last:return answer('UNKNOWN','unowned_terminal_command','provenance')
                refs.append(terminal_op)
                context['last_public_feedback']={k:world.robot.get(k) for k in
                    ('step','tcp_position_m','tcp_orientation_xyzw','gripper_opening','operation_id')}
                context['last_command']={'id':terminal_op,'state':last['state'],'acknowledged':last['state']=='succeeded'}
                context['prior_effects']=[dict(target=o['result'].get('target'),effect=o['result']['effect'],
                    status=o['result']['status'],operation_id=o['id']) for o in history
                    if o['capability']=='evidence.verify' and o['state']=='succeeded' and o['result'].get('effect')
                    and not o['result'].get('service_error')]
            context['terminal_evidence']={'frame_steps_left_to_right':photo['result']['observed_steps'],
                'instruction':'The rightmost panel is terminal. Earlier panels provide motion and identity context only. If the terminal relation is not observable, return unknown.'}
        prompt=[{'role':'system','content':'Evaluate the entire supplied goal only from the attached sensor evidence. Return JSON with verdict yes, no or unknown and a concise observation. Every requested condition must be visible for yes.'},
                message({'goal':predicate or row['current_goal'],'constraints':row['goal_constraints'],**context},
                        [frame['result']['artifact_id'] for frame in frames])]
        if 'terminal_evidence' in context:
            prompt[0]['content']=('Check the complete requested physical goal in the rightmost public image. '
                'Earlier images and feedback are context only. Prior placement or a motion command cannot prove the final state. '
                'A held or ambiguous object above a support is not confirmed placed. Return only JSON with verdict '
                'yes, no or unknown and one short observation. Use unknown if obscured or uncertain.')
        if effect=='inside':
            prompt[0]['content']=('Is the identified target physically inside the specified container in the last '
                'view? Earlier views establish identity. Overlap alone cannot establish containment. '
                'Return JSON with verdict yes/no/unknown and observation. Ambiguity means unknown.')
        if effect=='supported_by':
            prompt[0]['content']=(
                'Judge only whether the target is physically resting on the specified support in the LAST image. '
                'Use earlier views for identity. Check separation from the fingers and a stable resting pose. '
                'An open gripper alone proves nothing. Stacking on another item is valid when the specified '
                'destination supports the stack and the goal permits it. Airborne or still held is not placed. '
                'Use visible contact, resting pose and depth cues. Image overlap alone is insufficient. '
                'Answer yes for clear support, no for clear separation or another support, and unknown if occlusion, '
                'identity ambiguity or unclear contact prevents judgment. Return only JSON with verdict '
                '(yes/no/unknown) and observation (one short sentence of visible evidence).')
        if dense:
            prompt=[{'role':'system','content':(
                'Determine whether the requested object is physically held by the gripper and lifted clear of its support. '
                'Answer yes only when the requested object is visibly held. '
                'Answer no when the requested object is clearly not held, remains on its support, or has been dropped. '
                'If occlusion or object identity prevents a reliable judgment, answer unknown. '
                'Return only a JSON object with verdict (yes/no/unknown) and observation (one short sentence).')},
                message(context,[start,metrics['after_artifact_id']])]
        elif effect=='payload_held':
            prompt[0]['content']=(
                'Use the public sensor images and measured receipts for this specific grasp. Treat earlier assessments '
                'as fallible history. Return only JSON with verdict (yes/no/unknown), observation (one short sentence), '
                'identified (boolean for reliable source identity), visibility (clear/partial/occluded/unknown), conflict (boolean), '
                'source_surface (exposed/occupied/occluded/unknown), table_target (original/elsewhere/absent/unknown), '
                'and basis (lifted_with_gripper/table_disappearance/visible_target_separated/observed_drop/inconclusive). '
                'Use partial only if visible parts identify the object and establish what supports it.')
        if methods is not None and 'vlm' not in methods:
            if receipt_context.get('prior_verification_id'):
                return answer('UNKNOWN','unchanged_view_no_new_evidence','combined')
            return answer('UNKNOWN','insufficient_requested_evidence','combined')
        # Key by physical evidence, not a policy revision, requested methods or model call id.
        subject=receipt_context.get('object_id') or target
        evidence_key=[effect,subject,receipt_context.get('destination_object_id') or destination_id,
                      active_grip_id,receipt_context.get('inspection_view') or photo['result']['artifact_id'],
                      receipt_context.get('resource_handle'),None if subject else predicate or row['current_goal']]
        previous=next((o for o in reversed(history) if o['capability']=='evidence.verify'
                       and (o.get('result') or {}).get('service_failure_key')==evidence_key),None)
        if previous:
            refs.append(previous['id'])
            receipt_context.update(service_error=True,failed_verifier_operation=previous['id'])
            return answer('UNKNOWN','no_new_evidence_after_verifier_error','service_error')
        owner={**parent.owner,'call_id':parent.id,'causal_operation_ids':causes}
        if dense:
            # The ledger covers completed calls. Reserve the view here before yielding
            # so concurrent DAG branches cannot both issue the same supplemental request.
            world.refresh()
            if world.episode!=key[0] or world.robot['artifact_id']!=metrics['after_artifact_id']:
                return answer('UNKNOWN','scene_changed_during_verification','provenance')
            if key in world.inspection_views:
                receipt_context['service_error']=True
                return answer('UNKNOWN','inspection_view_already_requested','service_error')
            world.inspection_views.add(key)
            receipt_context['vlm_calls']=1
        try:
            reply=await agent.infer(row,prompt,owner)
            parsed=_visual_result(reply,ladder and effect=='payload_held')
            status={'yes':'PASS','no':'FAIL','unknown':'UNKNOWN'}.get(parsed.get('verdict'),'UNKNOWN')
            reason=parsed.get('observation') or 'inconclusive_visual_evidence'
            if dense:
                receipt_context['visual_assessment']={k:parsed[k] for k in ('verdict','observation')}
            elif effect=='payload_held':
                from agentic.kernel.services.physical_evidence import retention_verdict
                status=retention_verdict(parsed)
                receipt_context['visual_assessment']={k:parsed.get(k) for k in
                    ('identified','visibility','basis','conflict','verdict','source_surface','table_target')}
        except (AgenticError,ValueError,TypeError,AttributeError,TimeoutError) as exc:
            reason=('verifier_timeout' if isinstance(exc,TimeoutError) else exc.code if isinstance(exc,AgenticError)
                    else str(exc) if isinstance(exc,ValueError) else 'invalid_verifier_response')
            receipt_context.update(service_error=True,service_failure_key=evidence_key)
            refs.extend(o['id'] for o in agent.history(parent.task_id) if o['owner']==owner)
            return answer('UNKNOWN',reason,'service_error')
        refs.extend(o['id'] for o in agent.history(parent.task_id) if o['owner']==owner)
        checks.append(dict(method='vlm',status=status,reason=reason))
        return answer(status,reason,'vlm')

    async def bind_targets(self,artifact_id,targets,method='auto'):
        """Bind the names and regions you identified in an observed image to segmented RGB-D surfaces. Auto uses CPU geometry when installed; vlm spends one shared inference. Returns bindings with state BOUND or UNKNOWN and measured position_m."""
        import json
        import math
        from agentic.execution.acb.planning import message
        from agentic.kernel.identity import identity
        op=self.kernel.scheduler.operations[identity.get()['operation_id']]
        row=self.kernel.acbs.store.read(op.task_id)
        agent=self.kernel.acbs.agent
        photo=next((o for o in agent.history(op.task_id) if o['state']=='succeeded'
                    and isinstance(o.get('result'),dict) and o['result'].get('image_available')
                    and o['result'].get('artifact_id')==artifact_id),None)
        if not photo:raise AgenticError('evidence','Unknown source image for this ACB')
        image=photo['result']
        for t in targets:
            if not isinstance(t,dict) or not text_arg(t.get('name')) or not t['name']:
                raise AgenticError('arguments','Provide a name, pixel [x,y], and bounds [left,top,right,bottom]')
            xy=t.get('pixel');box=t.get('bounds')
            if not isinstance(xy,list) or len(xy)!=2 or not isinstance(box,list) or len(box)!=4 or any(type(i)!=int for i in xy+box):
                raise AgenticError('arguments','Expected integer pixel and region bounds')
            if not (0<=box[0]<xy[0]<box[2]<image['width'] and 0<=box[1]<xy[1]<box[3]<image['height']):
                raise AgenticError('arguments','Target must lie inside the supplied observed region')
        owner={**op.owner,'call_id':op.id,'causal_operation_ids':[op.id,photo['id']]}
        if method=='geometry' or (method=='auto' and 'perception.compare_instance' in self.catalog.capabilities):
            bindings=[]
            for t in targets:
                result=await agent.call(row,owner,'perception.compare_instance',{'before':artifact_id,'target':t})
                b=dict(**{k:t[k] for k in ('name','pixel','bounds')},state='UNKNOWN',artifact_id=artifact_id,
                       acquired_at=image['acquired_at'],source_operation_id=photo['id'],method='geometry',
                       reason=result['reason'])
                if result['status']=='PASS':
                    b.update(state='BOUND',position_m=result['position_m'],frame_id='base')
                bindings.append(b)
            return dict(bindings=bindings,binding_operation_id=op.id)
        question='Inspect each labeled bounding box and contact pixel in this actual image. Return JSON with matches, an ordered array of booleans. Use true only if the named instance occupies the region and the pixel visibly lies on its surface. Ambiguity or background is false.'
        reply=await agent.infer(row,[{'role':'system','content':question},
                    message({'size':[image['width'],image['height']],'targets':targets},[artifact_id])],owner)
        matches=json.loads(reply['content']).get('matches')
        if not isinstance(matches,list) or len(matches)!=len(targets) or any(type(x)!=bool for x in matches):
            raise AgenticError('evidence','Vision verifier returned no usable region decisions')
        bindings=[]
        for t,match in zip(targets,matches):
            binding=dict(name=t['name'],state='UNKNOWN',artifact_id=artifact_id,pixel=t['pixel'],bounds=t['bounds'],
                         acquired_at=image['acquired_at'],source_operation_id=photo['id'])
            if match:
                projected=await agent.call(row,owner,'robot.pixel_to_base',
                                  dict(artifact_id=artifact_id,x=t['pixel'][0],y=t['pixel'][1]))
                p=projected['position_m']
                if projected['frame_id']=='base' and len(p)==3 and all(math.isfinite(v) for v in p):
                    binding.update(state='BOUND',position_m=p,frame_id='base')
            bindings.append(binding)
        return {'bindings':bindings,'binding_operation_id':op.id}

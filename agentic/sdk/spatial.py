"""Native metric planning capabilities. The Kernel installs the service for supported devices."""
from agentic.sdk.contracts import Contract, TOKEN, VEC3, obj
from agentic.sdk.invocation import Call, Method
from agentic.sdk.types import Request

_TEXT={'type':'string','minLength':1,'maxLength':2048}
_PIXEL={'type':'array','items':{'type':'integer','minimum':0}}
_TARGET=obj({'name':_TEXT,'pixel':{**_PIXEL,'minItems':2,'maxItems':2},
             'bounds':{**_PIXEL,'minItems':4,'maxItems':4}},('name','pixel','bounds'))
key = TOKEN
common = {'before':key,'instance_id':key}
destination = {**common,'object_frame':key,'destination_id':key,'yaw_rad':{'type':'number','minimum':-3.141593,'maximum':3.141593}}
SPECS = [
    ('perception.locate','Segment a named region in a current snapshot, fit its calibrated point cloud and save mask and points. Use object_id for tracked identity. confirm_stationary checks only surface continuity and does not return an instance. backend defaults to the configured perception adapter.',
     {'before':key,'target':_TARGET,'object_id':key,'confirm_stationary':{'type':'boolean'},'backend':{'type':'string','enum':['sam3','grabcut']}}, ('before',),
     ['instance_id','object_id','observation_id','center_m','extent_m','yaw_rad','support_z_m','mask_ref','point_cloud_ref','quality']),
    ('grasp.plan','In World State use object_id and a required destination_object_id. Default natural release plans a checked low drop. Use release_strategy=precise only for explicit precision placement. retry_release=True requests an alternate interior site after a missed drop. The kernel resolves both in one current exposure. Legacy before and instance_id remain supported. Returns ranked candidates using observed contact, tolerance and calibrated IK. Use top_k and exclude_sections on the current observation. Explicit section addresses the original five-slab grid. With backend=graspgenx, use each candidate orientation_xyzw unchanged throughout approach/contact/inspection. For a transfer, supply destination_id from the same snapshot and optional next_instance_id. operation_plan contains named approach, contact, inspection, optional clearance (lift vertically before transit if present), transit, release and retreat poses; each has position_m, orientation_xyzw, speed_scale. Verify actual effects between stages. After confirmed empty or lost payload, obtain a fresh snapshot, rebind its identity, and pass recovery_from (verification Operation ID) before moving. UNKNOWN needs supplementary evidence in place.',
     {**common,'release_strategy':{'type':'string','enum':['natural','precise']},'retry_release':{'type':'boolean'},'object_id':key,'destination_object_id':key,'recovery_from':key,'destination_id':key,'next_instance_id':key,'later_goals':{'type':'integer','minimum':0,'maximum':32},'backend':{'type':'string','enum':['geometry','graspgenx']},'section':{'type':'integer','minimum':0,'maximum':4},'top_k':{'type':'integer','minimum':1,'maximum':9},'exclude_sections':{'type':'array','maxItems':9,'items':{'type':'integer','minimum':0,'maximum':8}}},(),
     ['position_m','yaw_rad','approach_m','inspection_m','width_m','sections','pitch_rad','orientation_xyzw','control','method','candidates','operation_plan','alternatives']),
    ('motion.plan','Estimate observed transfer clearance for a measured payload and current camera frame. object_frame identifies its original geometry.',
     {**common,'object_frame':key,'start_m':VEC3,'end_m':VEC3},(*common,'start_m','end_m'),['clearance_z_m','waypoints','waypoint_poses']),
    ('placement.plan','In World State only for a verified held object. Supply current before plus persistent object IDs as instance_id and destination_id. A held plate-bound transfer only returns current plate_check, without motion planning. For place_on_support require reached transit then move_tip to the checked release and require arrival before opening. Never open high after a missed waypoint. For legacy transit-only paths after a missed carry with held_by PASS, snapshot and call placement.plan first. For other destinations execute the returned operation_plan without a new pickup.',
     destination,(*common,'destination_id'),['operation_plan','release_m','approach_m','retreat_m','yaw_rad','pitch_rad']),
    ('geometry.spatial_relation','Estimate observed footprint overlap and vertical separation between two named instances in the same frame.',
     {**common,'destination_id':key},(*common,'destination_id'),['footprint_overlap','vertical_gap_m','relation','source_name','destination_name']),
    ('push.plan','Compute a support-plane push segment for two instances observed in the same snapshot.',
     {**common,'destination_id':key},(*common,'destination_id'),['start_m','end_m'])]

number={'type':'number'}
vec2={'type':'array','items':number,'minItems':2,'maxItems':2}
result_fields={
    'orientation_xyzw':{'type':'array','items':number,'minItems':4,'maxItems':4},
    'operation_plan':{'type':'object'},'alternatives':{'type':'array','items':{'type':'object'}},
    'control':{'type':'object'},'method':_TEXT,
    'status':{'type':'string','enum':['PASS','FAIL','UNKNOWN']},'reason':_TEXT,
    'object_id':TOKEN,'candidates':{'type':'array','items':{'type':'object'}},'waypoint_poses':{'type':'array','items':{'type':'object'}},'pitch_rad':number,'instance_id':TOKEN,'observation_id':TOKEN,'center_m':VEC3,'extent_m':VEC3,'yaw_rad':number,
    'support_z_m':number,'mask_ref':_TEXT,'point_cloud_ref':_TEXT,'quality':{'type':'object'},
    'position_m':VEC3,'approach_m':VEC3,'inspection_m':VEC3,'width_m':number,
    'sections':{'type':'array','items':vec2},'clearance_z_m':number,'waypoints':{'type':'array','items':VEC3},
    'release_m':VEC3,'retreat_m':VEC3,'start_m':VEC3,'end_m':VEC3,'footprint_overlap':number,
    'vertical_gap_m':number,'relation':_TEXT,'source_name':_TEXT,'destination_name':_TEXT}
CONTRACTS={}
for name,description,properties,required,outputs in SPECS:
    output=obj({field:result_fields[field] for field in ['status','reason',*outputs]},('status',),extra=True)
    CONTRACTS[name]=Contract(name,description,obj(properties,required),output,
                             timeout_s=180 if name=='grasp.plan' else 30)

class Query(Request):
    def __init__(self,params):
        self.params=params

    def to_params(self):
        return {k:v for k,v in self.params.items() if v is not None}


class SpatialSDK:
    def __init__(self,channel):
        self.channel=channel

    def call(self,name,params):
        return Call(self.channel,Method(CONTRACTS[name],Query,dict),Query(params))


VERIFY_INPUT = obj({
    'observation_id': _TEXT, 'artifact_id': _TEXT, 'predicate': _TEXT,
    'effect': {'type': 'string', 'enum': ['payload_held','supported_by','inside','tip_at']}, 'target': _TEXT,
    'instance_id':_TEXT,'destination_id':_TEXT,'object_id':TOKEN,'destination_object_id':TOKEN,
    'position_m':{'type':'array','minItems':3,'maxItems':3,'items':{'type':'number'}},
    'before_artifact_id': _TEXT, 'grip_operation_id': _TEXT, 'pose_operation_id': _TEXT,
    'binding_operation_id': _TEXT,
    'methods': {'type':'array','minItems':1,'maxItems':3,
                'items':{'type':'string','enum':['sensor','geometry','vlm']}},
})


class EvidenceSDK(SpatialSDK):
    def verify(self, **params):
        contract=Contract('evidence.verify','Verify a physical effect using owned evidence.',
                          VERIFY_INPUT,obj({'status':{'enum':['PASS','FAIL','UNKNOWN']}},('status',),extra=True))
        return Call(self.channel,Method(contract,Query,dict),Query(params))


class PerceptionSDK(SpatialSDK):
    def locate(self,before,target=None,object_id=None,backend=None,confirm_stationary=None):
        return self.call('perception.locate',dict(before=before,target=target,object_id=object_id,backend=backend,confirm_stationary=confirm_stationary))


class GraspSDK(SpatialSDK):
    def plan(self,before=None,instance_id=None,section=None,top_k=None,exclude_sections=None,backend=None,destination_id=None,next_instance_id=None,later_goals=None,recovery_from=None,object_id=None,destination_object_id=None,release_strategy=None,retry_release=None):
        return self.call('grasp.plan',dict(object_id=object_id,destination_object_id=destination_object_id,release_strategy=release_strategy,retry_release=retry_release,before=before,instance_id=instance_id,section=section,top_k=top_k,exclude_sections=exclude_sections,backend=backend,destination_id=destination_id,next_instance_id=next_instance_id,later_goals=later_goals,recovery_from=recovery_from))


class MotionSDK(SpatialSDK):
    def plan(self,before,instance_id,start_m,end_m,object_frame=None):
        return self.call('motion.plan',dict(before=before,instance_id=instance_id,start_m=start_m,
                                            end_m=end_m,object_frame=object_frame))


class PlacementSDK(SpatialSDK):
    def plan(self,before,instance_id,destination_id,object_frame=None,yaw_rad=None):
        return self.call('placement.plan',dict(before=before,instance_id=instance_id,
                                               destination_id=destination_id,object_frame=object_frame,yaw_rad=yaw_rad))


class GeometrySDK(SpatialSDK):
    def spatial_relation(self,before,instance_id,destination_id):
        return self.call('geometry.spatial_relation',dict(before=before,instance_id=instance_id,destination_id=destination_id))


class PushSDK(SpatialSDK):
    def plan(self,before,instance_id,destination_id):
        return self.call('push.plan',dict(before=before,instance_id=instance_id,destination_id=destination_id))

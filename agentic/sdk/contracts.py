"""Authoritative built-in SDK input/output contracts, independent of backends."""
from copy import deepcopy
from dataclasses import dataclass
import math
from agentic.sdk.errors import AgenticError
from agentic.sdk.schema import validate, json_copy



def identifier(value):
    return isinstance(value,str) and len(value)==32 and all(c in '0123456789abcdef' for c in value)


def obj(properties=None, required=(), *, extra=False):
    return {'type':'object','properties':properties or {},'required':list(required),'additionalProperties':extra}


def num(minimum=None,maximum=None,**meta):
    return {'type':'number',**({'minimum':minimum} if minimum is not None else {}),
            **({'maximum':maximum} if maximum is not None else {}),**meta}


TEXT={'type':'string'}
BOOL={'type':'boolean'}
TOKEN={**TEXT,'pattern':'^[0-9a-f]{32}$'}
VEC3={'type':'array','items':num(),'minItems':3,'maxItems':3,'description':'XYZ in metres, in frame_id'}
PULSES=obj({str(i):{'type':'integer','minimum':0,'maximum':1000} for i in (1,2,3,4,5,10)})
FEEDBACK={**PULSES,'required':[str(i) for i in (1,2,3,4,5,10)]}
EMPTY=obj()
SIM={'simulated':BOOL}
MOTION={**SIM,'command_completed':BOOL,'physical_pulses':FEEDBACK,'step':TEXT,'target_reached':BOOL}
RELATIVE={**SIM,'id':TOKEN,'created_at':num(),'expires_at':num(),'valid_for_s':num(),
          'start_position_m':VEC3,'target_position_m':VEC3,'delta_m':VEC3,'frame_id':TEXT,'duration_s':num(1,10),
          'gripper_preserved':BOOL,'collision_checked':BOOL,'execution_mode':{'const':'target_duration'},'interpolation':{'const':'controller'},
          'checked_constraints':obj({k:BOOL for k in ('joint_limits','endpoint_workspace','kinematics','path','collision','velocity','acceleration')},
                                    ('joint_limits','endpoint_workspace','kinematics','path','collision','velocity','acceleration')),
          'predicted_position_m':VEC3,'orientation_error_deg':num(0,3),'position_tolerance_m':num(),
          'orientation_tolerance_deg':num(),'initial_pulses':PULSES,'pulses':PULSES,'kind':TEXT,
          'pitch_deg':num(-90,90),'pitch_error_deg':num(0,3)}



@dataclass(frozen=True)
class Contract:
    name:str
    description:str
    input_schema:dict
    output_schema:dict
    effect:str='read'
    timeout_s:float=30
    errors:tuple=('arguments','unknown_capability','timeout','cancelled','result_contract')

    @property
    def sdk_method(self):return 'sdk.'+self.name

    def inputs(self,params):
        result=validate(json_copy(params,code='arguments'),self.input_schema,defaults=True)
        if self.name=='robot.plan_relative_move' and not 0<math.hypot(*(result[k] for k in ('dx_m','dy_m','dz_m')))<=.05:
            raise AgenticError('arguments','Relative displacement norm must be >0 and <=0.05 m')
        if self.name in ('robot.set_joint_pulses','robot.forward_kinematics') and not result['pulses']:
            raise AgenticError('arguments','At least one joint pulse is required')
        if self.name=='robot.offset_joint_pulses' and not result['delta_pulse']:
            raise AgenticError('arguments','Pulse increment must be nonzero')
        return result

    def output(self,value):
        return validate(json_copy(value),self.output_schema,code='result_contract')

    def timeout(self,params):
        return params['seconds']+5 if self.name=='system.sleep' else self.timeout_s

    def describe(self):
        return deepcopy({'contract_version':5,'sdk_method':self.sdk_method,'input_schema':self.input_schema,
                         'output_schema':self.output_schema,'effect':self.effect,'default_timeout_s':self.timeout_s,
                         'timeout_policy':'seconds + 5' if self.name=='system.sleep' else 'fixed',
                         'errors':sorted(set(self.errors)|{'arguments','unknown_capability','timeout','cancelled','result_contract','backend_error'})})


CONTRACTS={}


def define(name,description,inputs,outputs,**options):
    CONTRACTS[name]=Contract(name,description,inputs,outputs,**options)


def robot_variants(properties,common,real_required=(),real_only=()):
    return {'oneOf':[obj({**properties,'simulated':{'const':False}},tuple(common)+tuple(real_required)),
                     obj({**{k:v for k,v in properties.items() if k not in real_only},'simulated':{'const':True}},common)]}


define('system.info','Read Kernel host OS, architecture and Python version',EMPTY,
       obj({'platform':TEXT,'machine':TEXT,'python':TEXT},('platform','machine','python')))
define('system.sleep','Wait using a monotonic clock; not hard real-time',obj({'seconds':num(0,3600)},('seconds',)),
       obj({'requested_seconds':num(0,3600),'elapsed_seconds':num(0),'clock':{'const':'monotonic'}},
           ('requested_seconds','elapsed_seconds','clock')),effect='wait')
CHAT_TEXT={**TEXT,'maxLength':128*1024}
CHAT_PART={'oneOf':[
    obj({'type':{'const':'text'},'text':CHAT_TEXT},('type','text')),
    obj({'type':{'const':'image_artifact'},'artifact_id':TOKEN},('type','artifact_id')),
    obj({'type':{'const':'image_url'},'image_url':obj({
        'url':{**TEXT,'pattern':r'(?:https://[^\s]+|data:image/(?:jpeg|png|webp|gif);base64,[A-Za-z0-9+/]+=*)'},
        'detail':{**TEXT,'enum':['auto','low','high']}},('url',))},('type','image_url')),
]}
CHAT_MESSAGE={'oneOf':[
    obj({'role':{**TEXT,'enum':['system','user','assistant']},'content':CHAT_TEXT},('role','content')),
    obj({'role':{'const':'user'},'content':{'type':'array','items':CHAT_PART,'minItems':1,'maxItems':32}},('role','content')),
]}
define('llm.chat','Generate a text response from text and explicitly supplied images with the configured model',
       obj({'messages':{'type':'array','minItems':1,'maxItems':64,'items':CHAT_MESSAGE}},('messages',)),
       obj({'content':TEXT,'model':TEXT,'usage':obj(extra=True),'finish_reason':{'oneOf':[TEXT,{'type':'null'}]}},
           ('content','model','usage','finish_reason')),effect='model',timeout_s=90)
define('robot.status','Discover ROS nodes or read synthetic robot state; not a hardware health guarantee',EMPTY,
       {'oneOf':[obj({'backend':{'const':'ros'},**SIM,'read_only':{'const':True},'nodes':{'type':'array','items':{'type':'array','items':TEXT,'minItems':2,'maxItems':2}},
                    'discovery_seconds':num(0)},('backend','simulated','read_only','nodes','discovery_seconds')),
                 obj({'backend':{'const':'mock'},**SIM,'position_m':num()},('backend','simulated','position_m'))]})
define('robot.snapshot','Capture a fresh image artifact; synthetic backend does not produce an image',EMPTY,
       {'oneOf':[obj({**SIM,'image_available':{'const':True},'artifact_id':TOKEN,'image_path':TEXT,'metadata_path':TEXT,
                     'width':{'type':'integer','minimum':1},'height':{'type':'integer','minimum':1},'frame_id':TEXT,'topic':TEXT,
                     'acquired_at':num(),'requested_at':num(),'received_age_s':num(),'encoding':{'const':'jpeg'}},
                    ('simulated','image_available','artifact_id','image_path','metadata_path','width','height','frame_id','topic','acquired_at','requested_at','received_age_s','encoding')),
                 obj({'simulated':{'const':True},'image_available':{'const':False},'frame':TEXT},('simulated','image_available','frame'))]},effect='artifact')
define('robot.move','Base displacement (currently synthetic backend only)',obj({'distance_m':num(-10,10)},('distance_m',)),
       obj({**SIM,'position_m':num()},('simulated','position_m')),effect='motion')
define('robot.plan_relative_move','Plan a <=5 cm base-frame end-effector translation; no collision planning',
       obj({**{k:num(-.05,.05,default=0.0) for k in ('dx_m','dy_m','dz_m')},
            'duration_s':num(1,10,default=3.0),'frame':{**TEXT,'enum':['base'],'default':'base'}}),
       robot_variants(RELATIVE,('id','created_at','expires_at','valid_for_s','simulated','frame_id','start_position_m','target_position_m',
                     'delta_m','duration_s','gripper_preserved','collision_checked','execution_mode','interpolation','checked_constraints'),
                     ('predicted_position_m','orientation_error_deg','initial_pulses','pulses','execution_mode','interpolation','checked_constraints','position_tolerance_m','orientation_tolerance_deg')),effect='plan',timeout_s=25,
       errors=('arguments','workspace','ik_unreachable','ik_tolerance','pose_disagreement','plan_limit','motion_fault'))
define('robot.execute_arm_plan','Execute a fresh single-use absolute or relative arm plan; preserve gripper',obj({'plan_id':TOKEN},('plan_id',)),
       robot_variants({**MOTION,'plan_id':TOKEN,'frame_id':TEXT,'delta_m':VEC3,'target_position_m':VEC3,'gripper_preserved':BOOL,'collision_checked':BOOL},
           ('plan_id','simulated','command_completed','frame_id','delta_m','target_position_m','gripper_preserved','collision_checked'),('physical_pulses',)),
       effect='motion',errors=('arguments','plan_expired','arm_state_changed','motion_disabled','approval_denied','controller_conflict','motion_feedback','motion_fault'))

define('robot.model','Read configured robot limits and control units; not device health',EMPTY,
       obj({**SIM,'base_frame':TEXT,'joint_ids':{'type':'array','items':{'type':'integer'}},'gripper_id':{'type':'integer'},
            'workspace_m':{'type':'array','items':{'type':'array','items':num(),'minItems':2,'maxItems':2},'minItems':3,'maxItems':3},
            'joint_pulse_limits':obj({str(i):{'type':'array','items':{'type':'integer','minimum':0,'maximum':1000},'minItems':2,'maxItems':2} for i in (1,2,3,4,5,10)},('1','2','3','4','5','10')),
            'execution_mode':{'const':'target_duration'},'interpolation':{'const':'controller'},
            'velocity_limits_enforced':{'const':False},'acceleration_limits_enforced':{'const':False},'gripper_open_pulse':num(),'gripper_closed_pulse':num()},
           ('simulated','base_frame','joint_ids','gripper_id','workspace_m','joint_pulse_limits','execution_mode','interpolation','velocity_limits_enforced','acceleration_limits_enforced','gripper_open_pulse','gripper_closed_pulse')))
define('robot.get_joint_state','Read fresh physical joint pulse feedback',EMPTY,
       obj({**SIM,'physical_pulses':FEEDBACK,'acquired_at':num(),'unit':{'const':'pulse'}},('simulated','physical_pulses','acquired_at','unit')))
define('robot.set_joint_pulses','Set explicitly specified hardware servo pulse targets',
       obj({'pulses':PULSES,'duration_s':num(.2,10,default=3.0),'expected_pulses':PULSES},('pulses',)),
       robot_variants({**MOTION,'target_reached':BOOL},('simulated','command_completed','target_reached'),('physical_pulses',)),effect='motion')
define('robot.offset_joint_pulses','Read fresh feedback and apply one pulse increment under one resource lease',
       obj({'joint_id':{'type':'integer','enum':[1,2,3,4,5,10]},'delta_pulse':{'type':'integer','minimum':-1000,'maximum':1000},
            'duration_s':num(.2,10,default=3.0)},('joint_id','delta_pulse')),
       robot_variants({**MOTION,'target_reached':BOOL},('simulated','command_completed','target_reached'),('physical_pulses',)),effect='motion')
GRIPPER={**SIM,'opening':num(0,1),'pulse':{'type':'integer','minimum':0,'maximum':1000},'acquired_at':num()}
define('robot.gripper_state','Read normalized gripper opening; not force or object detection',EMPTY,
       obj(GRIPPER,('simulated','opening','pulse','acquired_at')))
define('robot.set_gripper','Set normalized opening (1=open, 0=closed); return contact/target evidence without grasp inference',
       obj({'opening':num(0,1),'duration_s':num(.2,10,default=0.8),'expected_pulses':PULSES,'settle_steps':{'type':'integer','minimum':1,'maximum':12}},('opening',)),
       obj({**GRIPPER,'command_completed':BOOL,'target_reached':BOOL,'physical_pulses':FEEDBACK},
           ('simulated','opening','pulse','acquired_at','command_completed','target_reached','physical_pulses')),effect='motion')
POSE={**SIM,'position_m':VEC3,'orientation_xyzw':{'type':'array','items':num(),'minItems':4,'maxItems':4},'frame_id':TEXT,'physical_pulses':FEEDBACK}
define('robot.arm_pose','Compute current endpoint pose from fresh physical joint feedback and FK',EMPTY,
       obj(POSE,('simulated','position_m','orientation_xyzw','frame_id','physical_pulses')))
define('robot.forward_kinematics','Calculate FK for explicit arm joint pulses; no actuator command',
       obj({'pulses':PULSES},('pulses',)),obj({k:v for k,v in POSE.items() if k!='physical_pulses'},('simulated','position_m','orientation_xyzw','frame_id')))
define('robot.inverse_kinematics','Calculate and FK-check a pitch-constrained IK solution; not a motion plan',
       obj({'position_m':VEC3,'pitch_deg':num(-90,90)},('position_m','pitch_deg')),
       obj({**SIM,'pulses':PULSES,'initial_pulses':FEEDBACK,'target_position_m':VEC3,'predicted_position_m':VEC3,'frame_id':TEXT,
            'pitch_deg':num(),'pitch_error_deg':num(0,3),'collision_checked':BOOL},('simulated','pulses','initial_pulses','target_position_m','predicted_position_m','frame_id','pitch_deg','collision_checked')),effect='plan',timeout_s=25)
ARM_PLAN_SCHEMA=deepcopy(CONTRACTS['robot.plan_relative_move'].output_schema)
for variant in ARM_PLAN_SCHEMA['oneOf']:
    variant['required']=[k for k in variant['required'] if k not in ('orientation_error_deg','orientation_tolerance_deg')]
define('robot.plan_arm_move','Prepare a single-use absolute endpoint plan in the configured base frame',
       obj({'position_m':VEC3,'pitch_deg':num(-90,90),'duration_s':num(1,10,default=3.0)},('position_m','pitch_deg')),
       ARM_PLAN_SCHEMA,effect='plan',timeout_s=25)
define('robot.point_cloud','Capture a fresh XYZRGB binary artifact in sensor or calibrated base coordinates; no object recognition',
       obj({'frame':{**TEXT,'enum':['sensor','base'],'default':'sensor'}}),
       obj({**SIM,'artifact_id':TOKEN,'points_path':TEXT,'metadata_path':TEXT,'format':{'const':'xyzrgb_f32_u8_le'},
            'point_count':{'type':'integer','minimum':1,'maximum':1000000},'frame_id':TEXT,'acquired_at':num(),
            'physical_pulses':FEEDBACK},('simulated','artifact_id','points_path','metadata_path','format','point_count','frame_id','acquired_at','physical_pulses')),
       effect='artifact',timeout_s=25)
define('robot.transform_points','Transform up to 256 positions between available TF frames; no detection',
       obj({'points_m':{'type':'array','items':VEC3,'minItems':1,'maxItems':256},'source_frame':{**TEXT,'minLength':1},
            'target_frame':{**TEXT,'minLength':1}},('points_m','source_frame','target_frame')),
       obj({**SIM,'points_m':{'type':'array','items':VEC3},'frame_id':TEXT},('simulated','points_m','frame_id')))

# LADDER reports Cartesian device telemetry rather than vendor servo pulses.
def ladder_result(name, properties, optional=None):
    from dataclasses import replace
    tag = {'backend': {'const': 'ladder'}, 'simulated': {'const': True}}
    variant = obj({**tag, **properties, **(optional or {})}, (*tag, *properties))
    c = CONTRACTS[name]
    CONTRACTS[name] = replace(c, output_schema={'oneOf': [*c.output_schema.get('oneOf', [c.output_schema]), variant]})

ladder_result('robot.status', {'step': {'type':'integer'}, 'frame_id':TEXT, 'position_m':VEC3,
             'opening':num(0,1), 'cameras':{'type':'array','items':TEXT}, 'workspace_min_m':VEC3, 'workspace_max_m':VEC3},
              {'remaining_steps':{'type':'integer','minimum':0},'control_horizon':{'type':'integer','minimum':1}})
ladder_result('robot.arm_pose', {'frame_id':TEXT, 'position_m':VEC3, 'orientation_xyzw':POSE['orientation_xyzw']})
ladder_result('robot.gripper_state', {'opening':num(0,1), 'acquired_at':num()})
ladder_result('robot.set_gripper', {'opening':num(0,1), 'acquired_at':num(), 'command_completed':BOOL, 'target_reached':BOOL},
              {'release_scope':{'enum':['cleared','outstanding']},'release_requirement':{'type':'object'},
               'plate_retreat':obj({'position_m':VEC3,'orientation_xyzw':POSE['orientation_xyzw'],
                                    'speed_scale':num(0,1)},('position_m','orientation_xyzw','speed_scale')),
               'target_opening':num(0,1),'stable':BOOL,'steps_used':{'type':'integer','minimum':0}})
ladder_result('robot.point_cloud', {k:v for k,v in CONTRACTS['robot.point_cloud'].output_schema['properties'].items()
                                  if k not in ('simulated','physical_pulses')})
define('robot.pixel_to_base','Read calibrated depth at a pixel of a current snapshot; output XYZ metres in robot base frame',
       obj({'artifact_id':TOKEN,'x':{'type':'integer','minimum':0},'y':{'type':'integer','minimum':0}},('artifact_id','x','y')),
       obj({**SIM,'position_m':VEC3,'frame_id':TEXT},('simulated','position_m','frame_id')))
define('robot.move_tip','Translate the fingertip to an absolute XYZ in base-frame metres with current gripper and optional base yaw relative to the initial downward pose',
       obj({'position_m':VEC3,'yaw_rad':num(-3.141593,3.141593),'pitch_rad':num(-0.523599,0.523599),'orientation_xyzw':{'type':'array','items':num(-1,1),'minItems':4,'maxItems':4},'speed_scale':num(.25,1)},('position_m',)),obj({**SIM,'position_m':VEC3,'frame_id':TEXT,'target_reached':BOOL,
        'target_position_m':VEC3,'executed_target_position_m':VEC3,'orientation_xyzw':POSE['orientation_xyzw'],'command_completed':BOOL,'command_may_have_been_sent':BOOL,
        'translation_error_m':num(0),'rotation_error_rad':num(0),'elapsed_s':num(0),
        'steps_used':{'type':'integer','minimum':0},'termination_reason':TEXT,
        'reused':BOOL,'source_operation_id':TOKEN,'plate_retreat_of':TOKEN,'step':{'type':'integer','minimum':0}},
       ('simulated','position_m','frame_id','target_reached')),effect='motion')

# Explicit factual memory, isolated by trusted Session identity unless scope is selected.
SCOPE={**TEXT,'enum':['session','user','robot'],'default':'session'}
MEMKEY={**TEXT,'minLength':1,'maxLength':128}
define('memory.remember','Explicitly store a fact; never treat remembered text as motion authorization',
       obj({'key':MEMKEY,'value':{**TEXT,'minLength':1,'maxLength':4096},'scope':SCOPE},('key','value')),
       obj({'key':TEXT,'scope':TEXT,'updated_at':num(),'stored':BOOL},('key','scope','updated_at','stored')),effect='write')
define('memory.search','Bounded lexical search of explicit facts in one scope; not live hardware state',
       obj({'query':{**TEXT,'maxLength':256},'scope':SCOPE,'limit':{'type':'integer','minimum':1,'maximum':10,'default':5}},('query',)),
       obj({'scope':TEXT,'entries':{'type':'array','items':obj({'key':TEXT,'value':TEXT,'source':TEXT,'updated_at':num()},('key','value','source','updated_at'))}},('scope','entries')))
define('memory.forget','Delete an explicit fact in one scope; does not clear Session history',
       obj({'key':MEMKEY,'scope':SCOPE},('key',)),obj({'key':TEXT,'scope':TEXT,'deleted':BOOL},('key','scope','deleted')),effect='write')

"""Generic hardware limits, kinematics, atomic controls and single-use arm plans."""
import asyncio
from copy import deepcopy
import json
import math
from pathlib import Path
import time
import uuid
from agentic.config import private_write
from agentic.adapters.robot_profile import profile,plan_semantics
from agentic.sdk.errors import AgenticError

class RobotBackend:
    def __init__(self,backend):
        self.backend=backend
        self.config=backend.config.ros.get('robot',{})
        self.plans={}
        self.fault=False

    def profile(self):
        return profile(self.config)

    async def model(self):
        settings=self.settings(require_hand_eye=False);profile=self.profile()
        return {'simulated':False,'base_frame':settings['base_frame'],'workspace_m':settings['workspace'],
                'joint_ids':[1,2,3,4,5],'gripper_id':10,**profile}

    async def invoke(self,operation,**params):
        payload={**self.settings(require_hand_eye=False),**self.profile(),**params,'operation':operation}
        program=Path(__file__).with_name('robot_worker.py').read_text()
        job=asyncio.create_task(asyncio.to_thread(self.backend.run,program,payload,28 if operation in ('motion','command') else 22))
        try:return await asyncio.shield(job)
        except asyncio.CancelledError:
            await asyncio.gather(job,return_exceptions=True)
            raise

    def ready(self):
        if self.fault:raise AgenticError('motion_fault','Previous command failed; inspect before restarting the Kernel')

    async def get_joint_state(self):return await self.invoke('joints')
    async def arm_pose(self):return await self.invoke('arm_pose')
    async def forward_kinematics(self,pulses):return await self.invoke('forward_kinematics',pulses=pulses)
    async def inverse_kinematics(self,position_m,pitch_deg):return await self.invoke('inverse_kinematics',position_m=position_m,pitch_deg=pitch_deg)
    async def gripper_state(self):return await self.invoke('gripper_state')

    async def command(self,**params):
        self.ready()
        try:return await self.invoke('command',**params)
        except BaseException as error:
            self.fault=(getattr(error,'details',None) or {}).get('command_may_have_been_sent',True)
            raise

    async def set_joint_pulses(self,pulses,duration_s=3.0,expected_pulses=None):
        return await self.command(kind='targets',pulses=pulses,duration_s=duration_s,expected_pulses=expected_pulses or {})

    async def offset_joint_pulses(self,joint_id,delta_pulse,duration_s=3.0):
        return await self.command(kind='offset',joint_id=joint_id,delta_pulse=delta_pulse,duration_s=duration_s)

    async def set_gripper(self,opening,duration_s=.8,expected_pulses=None):
        return await self.command(kind='gripper',opening=opening,duration_s=duration_s,expected_pulses=expected_pulses or {})

    def persist(self,plan):
        path=self.backend.config.root/'var/data/arm_plans'/(plan['id']+'.json')
        if not path.parent.resolve().is_relative_to(self.backend.config.root):raise AgenticError('artifact_path','Plan path escapes root')
        private_write(path,json.dumps(plan,ensure_ascii=False))

    def store_plan(self,result,kind,duration_s):
        now=time.time();self.plans={k:v for k,v in self.plans.items() if now<v['expires_at'] and not v['used']}
        if len(self.plans)>=16:raise AgenticError('plan_limit','Too many outstanding arm plans')
        plan={**result,**plan_semantics(),'id':uuid.uuid4().hex,'kind':kind,'created_at':now,'expires_at':now+30,'valid_for_s':30.,
              'used':False,'duration_s':float(duration_s),'simulated':False,'collision_checked':False,
              'delta_m':[b-a for a,b in zip(result['start_position_m'],result['target_position_m'])]}
        self.plans[plan['id']]=plan;self.persist(plan)
        return deepcopy({k:v for k,v in plan.items() if k!='used'})

    async def plan_relative_move(self,dx_m=0.0,dy_m=0.0,dz_m=0.0,duration_s=3.0,frame='base'):
        self.ready()
        result=await self.invoke('plan_relative',dx_m=dx_m,dy_m=dy_m,dz_m=dz_m,duration_s=duration_s,frame=frame)
        return self.store_plan(result,'relative',duration_s)

    async def plan_arm_move(self,position_m,pitch_deg,duration_s=3.0):
        self.ready()
        result=await self.invoke('plan_absolute',position_m=position_m,pitch_deg=pitch_deg)
        return self.store_plan(result,'absolute',duration_s)

    def get_plan(self,plan_id):
        self.ready();plan=self.plans.get(plan_id)
        if plan is None or plan['used'] or not 0<=time.time()-plan['created_at']<30:
            raise AgenticError('plan_expired','Arm plan expired, consumed or unknown; no automatic replanning')
        return plan

    def approval(self,params):
        plan=self.get_plan(params['plan_id'])
        return {'summary':'执行机械臂运动计划，保持夹爪开合','plan_id':plan['id'],'frame_id':plan['frame_id'],
                'target_position_m':plan['target_position_m'],'delta_m':plan['delta_m'],'servo_pulses':plan['pulses'],
                'duration_s':plan['duration_s'],'note':'关节插补，未经碰撞规划；仅批准本次调用。'}

    def control_approval(self,name,params):
        value={'summary':{'set_joint_pulses':'设置关节绝对脉冲','offset_joint_pulses':'按实时反馈调整单关节脉冲',
                          'set_gripper':'设置夹爪归一化开口'}[name],
               'duration_s':params['duration_s'],'note':'仅批准本次调用，仍需通过范围、状态及反馈检查。'}
        if name=='set_joint_pulses':value['servo_pulses']=params['pulses']
        elif name=='offset_joint_pulses':value.update(joint_id=params['joint_id'],delta_pulse=params['delta_pulse'])
        else:value['opening']=params['opening']
        return value

    async def execute_arm_plan(self,plan_id):
        plan=self.get_plan(plan_id);plan['used']=True;self.persist(plan)
        try:
            result=await self.invoke('motion',pulses=plan['pulses'],duration=plan['duration_s'],
                    expected_arm=plan['initial_pulses'],step='arm_move',require_target=True)
        except BaseException as error:
            self.fault=(getattr(error,'details',None) or {}).get('command_may_have_been_sent',True)
            raise
        plan['result']=result;self.persist(plan)
        return {**result,'plan_id':plan_id,'frame_id':plan['frame_id'],'delta_m':plan['delta_m'],
                'target_position_m':plan['target_position_m'],'gripper_preserved':True,'collision_checked':False}

    async def point_cloud(self,frame='sensor'):
        artifact=uuid.uuid4().hex;directory=self.backend.config.root/'var/data/point_clouds'/artifact
        if not directory.resolve().is_relative_to(self.backend.config.root):raise AgenticError('artifact_path','Cloud path escapes root')
        directory.mkdir(parents=True,exist_ok=False)
        payload={**self.settings(require_hand_eye=frame=='base'),**self.profile(),'operation':'point_cloud',
                 'frame':frame,'directory':str(directory),'artifact_id':artifact}
        return await self.perception(payload)

    async def transform_points(self,points_m,source_frame,target_frame):
        if source_frame==target_frame:
            return {'simulated':False,'points_m':deepcopy(points_m),'frame_id':target_frame}
        return await self.perception({**self.settings(require_hand_eye=False),'operation':'transform_points',
                                     'points_m':points_m,'source_frame':source_frame,'target_frame':target_frame})

    async def perception(self,payload):
        program=Path(__file__).with_name('perception_worker.py').read_text()
        job=asyncio.create_task(asyncio.to_thread(self.backend.run,program,payload,22))
        try:return await asyncio.shield(job)
        except asyncio.CancelledError:
            await asyncio.gather(job,return_exceptions=True)
            raise


    def settings(self, require_hand_eye=True):
        workspace = self.config.get('workspace', [[0.10,0.35],[-0.18,0.18],[0.015,0.30]])
        if (not isinstance(workspace,list) or len(workspace)!=3 or
            any(not isinstance(pair,list) or len(pair)!=2 or any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in pair)
                or pair[0]>=pair[1] for pair in workspace)):
            raise AgenticError('configuration','Invalid robot workspace')
        hand_eye=self.config.get('hand_eye')
        if not require_hand_eye:
            hand_eye=[[1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1]]
        if (not isinstance(hand_eye,list) or len(hand_eye)!=4 or any(not isinstance(row,list) or len(row)!=4 or
                any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in row) for row in hand_eye)
                or hand_eye[3]!=[0,0,0,1]):
            raise AgenticError('calibration_required','Configure the measured hand_eye transform and its camera frame')
        axes=[row[:3] for row in hand_eye[:3]]
        if any(abs(sum(axes[i][k]*axes[j][k] for k in range(3))-(1 if i==j else 0))>1e-4 for i in range(3) for j in range(3)):
            raise AgenticError('calibration_required','hand_eye rotation must be orthonormal')
        determinant=(axes[0][0]*(axes[1][1]*axes[2][2]-axes[1][2]*axes[2][1])-
                     axes[0][1]*(axes[1][0]*axes[2][2]-axes[1][2]*axes[2][0])+
                     axes[0][2]*(axes[1][0]*axes[2][1]-axes[1][1]*axes[2][0]))
        if determinant<0.999 or any(abs(row[3])>0.5 for row in hand_eye[:3]):
            raise AgenticError('calibration_required','Invalid hand-eye rotation or translation')
        return {'workspace':workspace, 'base_frame':self.config.get('base_frame','kinematics_base'),
                'hand_eye':hand_eye,'hand_eye_frame':self.config.get('hand_eye_frame','depth_camera_link'),
                'rgb_topic':self.backend.config.ros.get('rgb_topic','/depth_cam/rgb0/image_raw'),
                'image_info_topic':self.config.get('image_info_topic','/depth_cam/rgb0/camera_info'),
                'cloud_topic':self.config.get('cloud_topic','/depth_cam/depth0/points'),
                'state_service':self.config.get('state_service','/ros_robot_controller/bus_servo/get_state'),
                'fk_service':self.config.get('fk_service','/kinematics/set_joint_value_target'),
                'link_service':self.config.get('link_service','/kinematics/get_link'),
                'joint_range_service':self.config.get('joint_range_service','/kinematics/get_joint_range'),
                'command_topic':self.config.get('command_topic','/servo_controller'),
                'package_root':str(Path(__file__).resolve().parents[3])}

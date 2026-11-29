"""Synthetic generic robot; no object detection or grasp workflow."""
import asyncio
from copy import deepcopy
import json
import math
from pathlib import Path
import struct
import time
import uuid
from agentic.adapters.robot_profile import profile,plan_semantics
from agentic.sdk.errors import AgenticError

class MockRobot:
    def __init__(self,config=None):
        self.config=config;self.position=0.0;self.pulses={str(i):500 for i in (1,2,3,4,5,10)};self.plans={}

    async def status(self):return {'backend':'mock','simulated':True,'position_m':self.position}
    async def snapshot(self):
        await asyncio.sleep(.01)
        return {'simulated':True,'frame':'synthetic','image_available':False}
    async def move(self,distance_m):
        await asyncio.sleep(.08);self.position+=distance_m
        return {'simulated':True,'position_m':self.position}
    async def model(self):
        return {'simulated':True,'base_frame':'mock_base','joint_ids':[1,2,3,4,5],'gripper_id':10,
                'workspace_m':[[.1,.35],[-.18,.18],[.015,.30]],
                **profile(self.config.ros.get('robot',{}) if self.config else {})}
    async def get_joint_state(self):
        return {'simulated':True,'physical_pulses':dict(self.pulses),'acquired_at':time.time(),'unit':'pulse'}
    async def forward_kinematics(self,pulses):
        if not {str(i) for i in range(1,6)}<=pulses.keys():raise AgenticError('arguments','FK needs arm joints 1 through 5')
        if any(type(v) is not int or not 0<=v<=1000 for v in pulses.values()):raise AgenticError('joint_limit','Invalid synthetic pulses')
        position=[.2+(pulses['1']-500)*.001,(pulses['2']-500)*.001,.15+(pulses['3']-500)*.001]
        pitch=76+(pulses['4']-500)*.24;r=math.radians(pitch)/2
        return {'simulated':True,'position_m':position,'orientation_xyzw':[0,math.sin(r),0,math.cos(r)],'frame_id':'mock_base'}
    async def arm_pose(self):return {**await self.forward_kinematics(self.pulses),'physical_pulses':dict(self.pulses)}
    async def inverse_kinematics(self,position_m,pitch_deg):
        model=await self.model()
        if any(not bounds[0]<=v<=bounds[1] for v,bounds in zip(position_m,model['workspace_m'])):
            raise AgenticError('workspace','Synthetic endpoint outside workspace')
        pulses={'1':round(500+(position_m[0]-.2)/.001),'2':round(500+position_m[1]/.001),
                '3':round(500+(position_m[2]-.15)/.001),'4':round(500+(pitch_deg-76)/.24),'5':self.pulses['5']}
        pose=await self.forward_kinematics(pulses)
        return {'simulated':True,'pulses':pulses,'initial_pulses':dict(self.pulses),
                'target_position_m':list(position_m),'predicted_position_m':pose['position_m'],'frame_id':'mock_base',
                'pitch_deg':pitch_deg,'pitch_error_deg':0.,'collision_checked':False}
    async def check_targets(self,targets,expected=None):
        if expected and any(k not in self.pulses or abs(self.pulses[k]-v)>5 for k,v in expected.items()):
            raise AgenticError('arm_state_changed','Synthetic reference changed')
        if not targets:raise AgenticError('arguments','Empty targets')
        for k,v in targets.items():
            bounds=(await self.model())['joint_pulse_limits'].get(k)
            if bounds is None or type(v) is not int or not bounds[0]<=v<=bounds[1]:
                raise AgenticError('joint_limit','Synthetic target exceeds limits')
        if any(k!='10' for k in targets):
            model=await self.model()
            for pulses in (self.pulses,{**self.pulses,**targets}):
                pose=await self.forward_kinematics(pulses)
                if any(not b[0]<=v<=b[1] for v,b in zip(pose['position_m'],model['workspace_m'])):
                    raise AgenticError('workspace','Synthetic endpoint outside workspace')
    async def set_joint_pulses(self,pulses,duration_s=3.,expected_pulses=None):
        await self.check_targets(pulses,expected_pulses)
        await asyncio.sleep(.08);self.pulses.update(pulses)
        return {'simulated':True,'physical_pulses':dict(self.pulses),'step':'joint_move','command_completed':True,'target_reached':True}
    async def offset_joint_pulses(self,joint_id,delta_pulse,duration_s=3.):
        k=str(joint_id)
        return await self.set_joint_pulses({k:self.pulses[k]+delta_pulse},duration_s)
    async def gripper_state(self):
        model=await self.model();closed=model['gripper_closed_pulse'];opened=model['gripper_open_pulse']
        return {'simulated':True,'pulse':self.pulses['10'],'opening':max(0.,min(1.,(self.pulses['10']-closed)/(opened-closed))),
                'acquired_at':time.time()}
    async def set_gripper(self,opening,duration_s=.8,expected_pulses=None):
        model=await self.model();closed=model['gripper_closed_pulse'];opened=model['gripper_open_pulse']
        result=await self.set_joint_pulses({'10':round(closed+opening*(opened-closed))},duration_s,expected_pulses)
        return {**await self.gripper_state(),**{k:result[k] for k in ('physical_pulses','command_completed','target_reached')}}
    def store(self,result,kind,duration_s):
        now=time.time();self.plans={k:v for k,v in self.plans.items() if not v['used'] and now<v['expires_at']}
        if len(self.plans)>=16:raise AgenticError('plan_limit','Too many arm plans')
        plan={**result,**plan_semantics(),'id':uuid.uuid4().hex,'created_at':now,'expires_at':now+30,'valid_for_s':30.,'duration_s':duration_s,
              'kind':kind,'used':False,'gripper_preserved':True,'collision_checked':False}
        self.plans[plan['id']]=plan
        return deepcopy({k:v for k,v in plan.items() if k!='used'})
    async def plan_arm_move(self,position_m,pitch_deg,duration_s=3.):
        solution=await self.inverse_kinematics(position_m,pitch_deg);await self.check_targets(solution['pulses'])
        start=(await self.arm_pose())['position_m']
        return self.store({**solution,'start_position_m':start,'delta_m':[b-a for a,b in zip(start,position_m)]},'absolute',duration_s)
    async def plan_relative_move(self,dx_m=0.,dy_m=0.,dz_m=0.,duration_s=3.,frame='base'):
        start=(await self.arm_pose())['position_m'];pitch=76+(self.pulses['4']-500)*.24
        target=[v+d for v,d in zip(start,(dx_m,dy_m,dz_m))]
        solution=await self.inverse_kinematics(target,pitch);await self.check_targets(solution['pulses'])
        return self.store({**solution,'start_position_m':start,'delta_m':[dx_m,dy_m,dz_m]},'relative',duration_s)
    async def execute_arm_plan(self,plan_id):
        plan=self.plans.get(plan_id)
        if plan is None or plan['used'] or not 0<=time.time()-plan['created_at']<30:
            raise AgenticError('plan_expired','Synthetic arm plan expired or consumed')
        plan['used']=True
        result=await self.set_joint_pulses(plan['pulses'],plan['duration_s'],plan['initial_pulses'])
        return {**result,'plan_id':plan_id,'frame_id':'mock_base','delta_m':plan['delta_m'],
                'target_position_m':plan['target_position_m'],'gripper_preserved':True,'collision_checked':False}
    async def point_cloud(self,frame='sensor'):
        if self.config is None:raise AgenticError('configuration','Synthetic artifact capture needs a deployment root')
        artifact=uuid.uuid4().hex;directory=self.config.root/'var/data/point_clouds'/artifact
        if not directory.resolve().is_relative_to(self.config.root):raise AgenticError('artifact_path','Cloud path escapes root')
        directory.mkdir(parents=True);points=directory/'points.bin';metadata=directory/'metadata.json'
        # Synthetic sensor scene, not SDK object detection. Recognition happens in the App.
        scene=[(.20,0.,(255,0,0)),(.24,.06,(0,255,0)),(.26,-.06,(0,0,255)),(.28,.10,(255,255,0))]
        data=bytearray()
        for x,y,rgb in scene:
            for i in range(12):
                for j in range(12):
                    for k in range(2):data+=struct.pack('<fffBBB',x+(i-5.5)*.0012,y+(j-5.5)*.0012,.05+k*.0012,*rgb)
        points.write_bytes(data)
        result={'simulated':True,'artifact_id':artifact,'points_path':str(points),'metadata_path':str(metadata),
                'format':'xyzrgb_f32_u8_le','point_count':len(data)//15,'frame_id':'mock_base' if frame=='base' else 'mock_camera',
                'acquired_at':time.time(),'physical_pulses':dict(self.pulses)}
        metadata.write_text(json.dumps(result),encoding='utf-8')
        return result
    async def transform_points(self,points_m,source_frame,target_frame):
        if source_frame!=target_frame and not {source_frame,target_frame}<={'mock_base','mock_camera'}:
            raise AgenticError('transform_unavailable','Synthetic transform not configured')
        return {'simulated':True,'points_m':deepcopy(points_m),'frame_id':target_frame}

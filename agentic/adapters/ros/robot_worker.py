"""Generic ROS joint feedback, kinematics and bounded servo commands."""
import json
import math
import sys
import time
import uuid

class Failure(Exception):
    def __init__(self,code,message,details=None):self.code,self.message,self.details=code,message,details

class Worker:
    def joints(self):
        return {'simulated':False,'physical_pulses':self.pulses(),'unit':'pulse','acquired_at':time.time()}

    def fk(self,pulses):
        from kinematics_msgs.srv import SetJointValue
        if not {str(i) for i in range(1,6)}<=pulses.keys():raise Failure('arguments','FK requires joints 1 through 5')
        if any(k not in ('1','2','3','4','5','10') or type(v) is not int or not 0<=v<=1000 for k,v in pulses.items()):
            raise Failure('joint_limit','Invalid pulse input')
        request=SetJointValue.Request();request.joint_value=[float(pulses[str(i)]) for i in range(1,6)]
        result=self.call(SetJointValue,self.payload['fk_service'],request)
        if not result.solution:raise Failure('kinematics','No FK solution')
        p=result.pose.position;q=result.pose.orientation
        from agentic.adapters.ros.geometry import rotation
        try:rotation((q.x,q.y,q.z,q.w))
        except ValueError:raise Failure('kinematics','Invalid FK orientation') from None
        if any(not math.isfinite(v) for v in (p.x,p.y,p.z)):raise Failure('kinematics','Invalid FK position')
        return {'simulated':False,'position_m':[p.x,p.y,p.z],'orientation_xyzw':[q.x,q.y,q.z,q.w],'frame_id':self.payload['base_frame']}

    def forward_kinematics(self):return self.fk(self.payload['pulses'])

    def arm_pose(self):
        initial=self.pulses();result=self.fk(initial);current=self.pulses()
        if any(abs(current[k]-initial[k])>5 for k in initial):raise Failure('arm_moving','Joint state changed during FK')
        return {**result,'physical_pulses':initial}

    def in_workspace(self,point):
        if any(not b[0]<=v<=b[1] for v,b in zip(point,self.payload['workspace'])):
            raise Failure('workspace','Endpoint outside configured workspace')

    def solve_ik(self,initial,position,pitch):
        from agentic.adapters.ros.kinematics import Kinematics
        from agentic.sdk.errors import AgenticError
        try:return Kinematics(self).solve(initial,position,pitch)
        except AgenticError as error:raise Failure(error.code,error.message,error.details) from None

    def inverse_kinematics(self):
        position=[float(v) for v in self.payload['position_m']]
        self.in_workspace(position)
        initial=self.pulses();pitch=float(self.payload['pitch_deg'])
        pulses=self.solve_ik(initial,position,pitch)
        predicted=self.fk(pulses)
        from agentic.adapters.ros.geometry import rotation
        matrix=rotation(predicted['orientation_xyzw'])
        achieved_pitch=math.degrees(math.atan2(-matrix[2][0],math.hypot(matrix[0][0],matrix[1][0])))
        if math.dist(predicted['position_m'],position)>.003 or abs(achieved_pitch-pitch)>3:
            raise Failure('ik_tolerance','Returned solution exceeds 3 mm position or 3 degree pitch tolerance')
        after=self.pulses()
        if any(abs(after[k]-initial[k])>5 for k in initial):raise Failure('arm_moving','Joint state changed during IK')
        return {'simulated':False,'pulses':pulses,'initial_pulses':initial,'target_position_m':position,
                'predicted_position_m':predicted['position_m'],'frame_id':self.payload['base_frame'],
                'pitch_deg':pitch,'pitch_error_deg':abs(achieved_pitch-pitch),'collision_checked':False}

    def plan_absolute(self):
        solution=self.inverse_kinematics();start=self.fk(solution['initial_pulses'])['position_m']
        self.check_targets(solution['pulses'],solution['initial_pulses'])
        return {**{k:v for k,v in solution.items() if k not in ('simulated','collision_checked')},
                'start_position_m':start,'gripper_preserved':True,'position_tolerance_m':.003}

    def check_targets(self,targets,current):
        if not targets:raise Failure('arguments','At least one pulse target is required')
        for k,v in targets.items():
            if k not in current or type(v) is not int:raise Failure('arguments','Unknown joint or non-integral pulse')
            bounds=self.payload['joint_pulse_limits'][k]
            if not bounds[0]<=v<=bounds[1]:
                raise Failure('joint_limit','Joint target exceeds configured pulse bounds')
        if any(k!='10' for k in targets):
            self.in_workspace(self.fk(current)['position_m'])
            self.in_workspace(self.fk({**current,**targets})['position_m'])

    def command(self):
        self.motion_stage='target_validation';self.command_may_have_been_sent=False
        current=self.pulses();kind=self.payload['kind']
        expected=self.payload.get('expected_pulses',{})
        if any(k not in current or abs(current[k]-v)>5 for k,v in expected.items()):
            raise Failure('arm_state_changed','Physical state differs from the requested reference')
        if kind=='offset':
            k=str(self.payload['joint_id']);targets={k:current[k]+self.payload['delta_pulse']}
        elif kind=='gripper':
            opening=self.payload['opening'];low=self.payload['gripper_closed_pulse'];high=self.payload['gripper_open_pulse']
            targets={'10':round(low+opening*(high-low))}
        else:targets=self.payload['pulses']
        self.check_targets(targets,current)
        self.payload.update(pulses=targets,expected_arm=current,duration=self.payload['duration_s'],
                            step='gripper' if kind=='gripper' else 'joint_move',require_target=kind!='gripper')
        result=self.motion()
        if kind=='gripper':
            return {**self.gripper_from(result['physical_pulses']),**{k:result[k] for k in ('command_completed','target_reached','physical_pulses')}}
        return result

    def gripper_from(self,pulses):
        low=self.payload['gripper_closed_pulse'];high=self.payload['gripper_open_pulse'];pulse=pulses['10']
        return {'simulated':False,'pulse':pulse,'opening':max(0.,min(1.,(pulse-low)/(high-low))),'acquired_at':time.time()}

    def gripper_state(self):return self.gripper_from(self.pulses())
    def __init__(self, payload):
        import rclpy
        self.rclpy, self.payload = rclpy, payload
        rclpy.init()
        self.node = rclpy.create_node("agentic_arm_"+uuid.uuid4().hex[:12])
        self.clients = {}


    def call(self, service_type, name, request, timeout=3):
        key = (service_type, name)
        if key not in self.clients:
            self.clients[key] = self.node.create_client(service_type, name)
        client = self.clients[key]
        # These two endpoints only calculate FK/IK. Cold DDS request/reply matching
        # can take seconds even after service discovery reports readiness.
        response_timeout = max(timeout, 6) if name in (self.payload.get('fk_service'), self.payload.get('link_service'), self.payload.get('joint_range_service')) else timeout
        future = None
        try:
            if not client.wait_for_service(timeout_sec=timeout):
                raise Failure("ros_service", "Required service unavailable: " + name)
            future = client.call_async(request)
            self.rclpy.spin_until_future_complete(self.node, future, timeout_sec=response_timeout)
            if not future.done() or future.exception():
                raise Failure("ros_service", "Service did not return: " + name)
            result = future.result()
            if not result.success:
                raise Failure("ros_service", "Service rejected request: " + name)
            return result
        finally:
            if future is not None and not future.done():
                client.remove_pending_request(future)
                future.cancel()


    def pulses(self):
        from ros_robot_controller_msgs.msg import GetBusServoCmd
        from ros_robot_controller_msgs.srv import GetBusServoState
        request = GetBusServoState.Request()
        request.cmd = [GetBusServoCmd(id=i, get_position=1) for i in (1, 2, 3, 4, 5, 10)]
        response = self.call(GetBusServoState, self.payload['state_service'], request)
        if len(response.state) != 6:
            raise Failure("servo_feedback", "Physical servo position feedback is incomplete",
                          {'expected_state_count':6,'returned_state_count':len(response.state)})
        invalid=[i for i,value in zip((1,2,3,4,5,10),response.state) if len(value.position)!=1]
        if invalid:
            raise Failure("servo_feedback", "Physical servo position feedback is incomplete",
                          {'invalid_joint_ids':invalid,'returned_position_counts':{
                              str(i):len(value.position) for i,value in zip((1,2,3,4,5,10),response.state)}})
        return {str(i): int(value.position[0]) for i, value in zip((1, 2, 3, 4, 5, 10), response.state)}


    def plan_relative(self):
        from kinematics_msgs.srv import SetJointValue
        from agentic.adapters.ros.geometry import rotation
        from agentic.sdk.contracts import CONTRACTS
        CONTRACTS['robot.plan_relative_move'].inputs({k:self.payload[k] for k in ('dx_m','dy_m','dz_m','duration_s','frame')})
        initial=self.pulses()
        if any(not 0<=v<=1000 for v in initial.values()):
            raise Failure('servo_feedback','Physical feedback exceeds hardware range')
        def forward(pulses):
            request=SetJointValue.Request()
            request.joint_value=[float(pulses[str(i)]) for i in range(1,6)]
            result=self.call(SetJointValue,self.payload['fk_service'],request)
            if not result.solution:raise Failure('kinematics','No FK solution for the measured or planned pose')
            p=result.pose.position;q=result.pose.orientation
            position=[p.x,p.y,p.z]
            if any(not math.isfinite(v) for v in position):raise Failure('kinematics','Invalid FK position')
            try:matrix=rotation((q.x,q.y,q.z,q.w))
            except ValueError:raise Failure('kinematics','Invalid FK orientation') from None
            return position,matrix
        start,orientation=forward(initial)
        target=[v+self.payload[k] for v,k in zip(start,('dx_m','dy_m','dz_m'))]
        for position in (start,target):
            if any(not bounds[0]<=v<=bounds[1] for v,bounds in zip(position,self.payload['workspace'])):
                raise Failure('workspace','Current or target endpoint lies outside the configured workspace')
        pitch=math.degrees(math.atan2(-orientation[2][0],math.hypot(orientation[0][0],orientation[1][0])))
        pulses=self.solve_ik(initial,target,pitch)
        self.check_targets(pulses,initial)
        achieved,final_orientation=forward(pulses)
        # Validate the actual returned joint solution, rather than trusting IK success.
        trace=sum(orientation[i][j]*final_orientation[i][j] for i in range(3) for j in range(3))
        angle=math.degrees(math.acos(max(-1,min(1,(trace-1)/2))))
        if math.dist(achieved,target)>0.003 or angle>3:
            raise Failure('ik_tolerance','IK cannot preserve endpoint position within 3 mm and orientation within 3 degrees')
        current=self.pulses()
        if any(abs(current[k]-initial[k])>5 for k in initial):
            raise Failure('arm_moving','Physical state changed during relative planning')
        return {'start_position_m':start,'target_position_m':target,'predicted_position_m':achieved,
                'orientation_error_deg':angle,'frame_id':self.payload['base_frame'],
                'initial_pulses':initial,'pulses':pulses,'gripper_preserved':True,
                'position_tolerance_m':0.003,'orientation_tolerance_deg':3}


    def motion_message(self):
        from servo_controller_msgs.msg import ServosPosition, ServoPosition
        msg = ServosPosition()
        msg.position_unit = 'pulse'
        # JSON accepts integral seconds, while generated ROS float64 setters do not.
        msg.duration = float(self.payload['duration'])
        msg.position = [ServoPosition(id=int(k),position=float(v)) for k,v in self.payload['pulses'].items()]
        return msg


    def motion(self):
        from servo_controller_msgs.msg import ServosPosition
        self.motion_stage='message_construction'
        self.command_may_have_been_sent=False
        # Validate message construction before creating any command publisher.
        msg = self.motion_message()
        # Only this endpoint publishes commands; observation and planning remain read-only.
        deadline = time.monotonic()+2
        while time.monotonic()<deadline:self.rclpy.spin_once(self.node,timeout_sec=0.1)
        # DDS graph disposal can lag a clean endpoint shutdown. Wait; never ignore a foreign writer by name.
        self.motion_stage='publisher_conflict_check'
        settle=time.monotonic()+5
        while True:
            writers = self.node.get_publishers_info_by_topic(self.payload['command_topic'])
            foreign=[writer.node_name for writer in writers if writer.node_name!='init_pose']
            if not foreign:break
            if time.monotonic()>=settle:
                raise Failure("controller_conflict", "Other servo publishers remain: "+', '.join(sorted(set(foreign))))
            self.rclpy.spin_once(self.node,timeout_sec=0.1)
        self.motion_stage='state_check'
        actual = self.pulses()
        if any(abs(actual[k]-value)>15 for k,value in self.payload['expected_arm'].items()):
            raise Failure("arm_state_changed", "Arm moved since planning or the previous step")
        self.motion_stage='controller_discovery'
        publisher = self.node.create_publisher(ServosPosition,self.payload['command_topic'],1)
        deadline = time.monotonic()+3
        while not publisher.get_subscription_count() and time.monotonic()<deadline:
            self.rclpy.spin_once(self.node,timeout_sec=0.1)
        if not publisher.get_subscription_count():
            raise Failure("controller_missing", "No servo controller subscribes to the configured command topic")
        self.motion_stage='publish'
        self.command_may_have_been_sent=True
        publisher.publish(msg)
        end = time.monotonic()+msg.duration+0.4
        while time.monotonic()<end:self.rclpy.spin_once(self.node,timeout_sec=0.05)
        self.motion_stage='feedback'
        feedback = self.pulses()
        self.node.destroy_publisher(publisher)
        time.sleep(0.1)
        reached=all(abs(feedback[k]-value)<=18 for k,value in self.payload['pulses'].items())
        if self.payload.get('require_target',True) and not reached:
            raise Failure('motion_feedback','Servo target not reached; no automatic retry')
        return {'step':self.payload['step'],'physical_pulses':feedback,'simulated':False,
                'command_completed':True,'target_reached':reached}




def main():
    worker = None
    payload = {}
    try:
        payload = json.load(sys.stdin)
        sys.path.insert(0,payload['package_root'])
        worker = Worker(payload)
        if payload['operation'] not in ('joints','arm_pose','forward_kinematics','inverse_kinematics','plan_absolute','plan_relative','motion','command','gripper_state'):
            raise Failure('operation','Unknown generic robot operation')
        result = {'ok':True,'result':getattr(worker,payload['operation'])()}
        # Convert serialization failures into structured errors before leaving the guarded section.
        json.dumps(result,allow_nan=False)
    except Failure as error:
        result = {'ok':False,'error':{'code':error.code,'message':error.message,'details':{**failure_details(worker,payload),**(error.details or {})}}}
    except Exception as error:
        details=failure_details(worker,payload)
        details['exception_type']=type(error).__name__
        result = {'ok':False,'error':{'code':'robot_backend',
                  'message':'ROS robot endpoint failed during '+details['stage']+' ('+type(error).__name__+')',
                  'details':details}}
    finally:
        if worker:
            worker.node.destroy_node();worker.rclpy.shutdown()
    print(json.dumps(result))


def failure_details(worker,payload):
    return {'stage':getattr(worker,'motion_stage',payload.get('operation','initialization')),
            'command_may_have_been_sent':bool(getattr(worker,'command_may_have_been_sent',False))}


if __name__ == "__main__":
    main()

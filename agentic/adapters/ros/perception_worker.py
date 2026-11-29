"""Generic fresh point-cloud artifacts and TF point transforms. No object logic."""
import json
from pathlib import Path
import sys
import time


def capture(worker):
    import numpy as np
    from sensor_msgs.msg import PointCloud2
    from rclpy.qos import qos_profile_sensor_data
    from agentic.adapters.ros.robot_worker import Failure
    from agentic.adapters.ros.geometry import rotation
    frames=[]
    def receive(message):
        stamp=message.header.stamp.sec+message.header.stamp.nanosec/1e9
        if -.5<=time.time()-stamp<=1:frames[:]=[message]
    sub=worker.node.create_subscription(PointCloud2,worker.payload['cloud_topic'],receive,qos_profile_sensor_data)
    before=worker.pulses();end=time.monotonic()+4
    while not frames and time.monotonic()<end:worker.rclpy.spin_once(worker.node,timeout_sec=.1)
    if not frames:raise Failure('cloud_timeout','No fresh XYZRGB point cloud')
    cloud=frames[-1];stamp=cloud.header.stamp.sec+cloud.header.stamp.nanosec/1e9
    if not -.5<=time.time()-stamp<=1:raise Failure('stale_observation','Point cloud became stale')
    current=worker.pulses()
    if any(abs(current[k]-before[k])>5 for k in current):
        raise Failure('arm_moving','Joint state changed during capture',
                      {'before_pulses':before,'after_pulses':current,'deltas':{k:current[k]-before[k] for k in current}})
    fields={f.name:f for f in cloud.fields};count=cloud.width*cloud.height
    if not 0<count<=1000000 or not {'x','y','z','rgb'}<=fields.keys() or cloud.point_step<16 or cloud.row_step<cloud.width*cloud.point_step:
        raise Failure('cloud_format','A bounded XYZRGB cloud is required')
    if len(cloud.data)<(cloud.height-1)*cloud.row_step+cloud.width*cloud.point_step:
        raise Failure('cloud_format','Truncated point cloud')
    if any(fields[k].datatype!=7 or fields[k].count!=1 for k in ('x','y','z')) or fields['rgb'].datatype not in (6,7):
        raise Failure('cloud_format','XYZ must be float32; packed RGB must be uint32 or float32')
    if any(not 0<=fields[k].offset<=cloud.point_step-4 for k in ('x','y','z','rgb')):
        raise Failure('cloud_format','Invalid point field offset')
    endian='>' if cloud.is_bigendian else '<'
    def column(k,kind):
        return np.ndarray((cloud.height,cloud.width),dtype=endian+kind,buffer=cloud.data,
                          offset=fields[k].offset,strides=(cloud.row_step,cloud.point_step)).reshape(-1)
    xyz=np.column_stack([column(k,'f4') for k in ('x','y','z')]);packed=column('rgb','u4')
    mask=np.isfinite(xyz).all(axis=1)&(xyz[:,2]>0)
    xyz=xyz[mask];packed=packed[mask]
    if not len(xyz):raise Failure('cloud_format','No finite points')
    frame=cloud.header.frame_id
    if not frame:raise Failure('cloud_format','Point cloud has no source frame')
    if worker.payload['frame']=='base':
        if frame!=worker.payload['hand_eye_frame']:raise Failure('calibration_frame','Cloud frame differs from hand-eye calibration')
        pose=worker.fk(current);eye=np.asarray(worker.payload['hand_eye'])
        xyz=(xyz@eye[:3,:3].T+eye[:3,3])@np.asarray(rotation(pose['orientation_xyzw'])).T+pose['position_m']
        frame=worker.payload['base_frame']
    record=np.empty(len(xyz),dtype=[('xyz','<f4',(3,)),('rgb','u1',(3,))])
    record['xyz']=xyz;record['rgb']=np.column_stack([(packed>>shift)&255 for shift in (16,8,0)])
    directory=Path(worker.payload['directory']);points=directory/'points.bin';metadata=directory/'metadata.json'
    with points.open('xb') as stream:stream.write(record.tobytes())
    result={'simulated':False,'artifact_id':worker.payload['artifact_id'],'points_path':str(points),
            'metadata_path':str(metadata),'format':'xyzrgb_f32_u8_le','point_count':len(xyz),'frame_id':frame,
            'acquired_at':stamp,'physical_pulses':current}
    metadata.write_text(json.dumps(result),encoding='utf-8')
    return result


def transform(worker):
    import numpy as np
    from tf2_ros import Buffer,TransformListener
    from agentic.adapters.ros.robot_worker import Failure
    from agentic.adapters.ros.geometry import rotation
    p=worker.payload;source=p['source_frame'];target=p['target_frame']
    if source==target:points=p['points_m']
    else:
        buffer=Buffer();listener=TransformListener(buffer,worker.node);end=time.monotonic()+4;value=None
        while time.monotonic()<end:
            worker.rclpy.spin_once(worker.node,timeout_sec=.1)
            try:value=buffer.lookup_transform(target,source,worker.rclpy.time.Time()).transform;break
            except Exception:pass
        if value is None:raise Failure('transform_unavailable','Requested TF transform unavailable')
        q=value.rotation;t=value.translation
        points=(np.asarray(p['points_m'])@np.asarray(rotation((q.x,q.y,q.z,q.w))).T+[t.x,t.y,t.z]).tolist()
    return {'simulated':False,'points_m':points,'frame_id':target}


def main():
    worker=None
    try:
        payload=json.load(sys.stdin);sys.path.insert(0,payload['package_root'])
        from agentic.adapters.ros.robot_worker import Worker,Failure
        worker=Worker(payload)
        if payload['operation']=='point_cloud':result=capture(worker)
        elif payload['operation']=='transform_points':result=transform(worker)
        else:raise Failure('operation','Unknown perception operation')
        report={'ok':True,'result':result}
    except Exception as error:
        report={'ok':False,'error':{'code':getattr(error,'code','perception_backend'),
                  'message':getattr(error,'message','Perception worker failed ('+type(error).__name__+')'),
                  **({'details':error.details} if getattr(error,'details',None) is not None else {})}}
    finally:
        if worker:worker.node.destroy_node();worker.rclpy.shutdown()
    print(json.dumps(report))


if __name__=='__main__':main()

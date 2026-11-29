"""Application-owned color thresholds, component selection and target geometry."""
import colorsys
import math
import struct
from agentic.sdk.errors import AgenticError

COLORS={'red':lambda h:h<=20 or h>=340,'green':lambda h:65<=h<=170,
        'blue':lambda h:180<=h<=260,'yellow':lambda h:35<=h<65}


def select(cloud,context,color,model,minimum):
    from .geometry import clusters
    data=context.artifact(cloud['points_path']).read_bytes()
    if len(data)!=cloud['point_count']*15 or cloud['format']!='xyzrgb_f32_u8_le' or cloud['frame_id']!=model['base_frame']:
        raise AgenticError('cloud_format','App requires a complete base-frame XYZRGB artifact')
    points=[]
    for x,y,z,r,g,b in struct.iter_unpack('<fffBBB',data):
        if not all(math.isfinite(v) and bounds[0]<=v<=bounds[1] for v,bounds in zip((x,y,z),model['workspace_m'])):continue
        h,s,v=colorsys.rgb_to_hsv(r/255,g/255,b/255)
        if s>=.35 and v>=50/255 and COLORS[color](h*360):points.append((x,y,z))
    objects=clusters(points,minimum=minimum)
    if not objects:raise AgenticError('block_not_found','No matching block in the App workspace')
    if len(objects)!=1:raise AgenticError('ambiguous_target','Multiple matching blocks; specify a unique target')
    return {**objects[0],'color':color,'frame_id':cloud['frame_id'],'acquired_at':cloud['acquired_at'],
            'joint_pulses':cloud['physical_pulses'],'artifact_id':cloud['artifact_id'],'simulated':cloud['simulated']}

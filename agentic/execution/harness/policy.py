"""Strict transfer segment. Model values can only populate validated AST literals."""
import ast
import json
import re
from agentic.execution.native_ir import compile_graph

STEPS = (
    ('plan','grasp.plan','measured_scene','PASS'),
    ('acquire','robot.move_tip','plan.approach/contact','target_reached'),
    ('close','robot.set_gripper','plan.close_steps','command_completed'),
    ('lift','robot.move_tip','plan.inspection','command_completed'),
    ('held','evidence.verify','payload_held','not_FAIL'),
    ('carry','robot.move_tip','plan.clearance/transit','target_reached'),
    ('lower','robot.move_tip','plan.release_if_required','target_reached'),
    ('open','robot.set_gripper','plan.open_steps','target_reached'),
    ('retreat','robot.move_tip','open.plate_retreat','target_reached'),
    ('support','evidence.verify','supported_by','PASS'),
)


def contract():
    return [dict(id=name,call=call,ref=ref,require=check,
                 after=STEPS[i-1][0] if i else None,on_failure='return')
            for i,(name,call,ref,check) in enumerate(STEPS)]


def scene_input(scene,task,revision,done=()):
    items=[{k:o.get(k) for k in ('object_id','category','position_m','visible','last_seen_step')}
           for o in scene['objects']]
    ids=[o['object_id'] for o in items]
    if len(ids)!=len(set(ids)) or any(not isinstance(i,str) or not re.fullmatch('[0-9a-f]{32}',i) for i in ids):
        raise ValueError('unresolved identity')
    destinations=[o['object_id'] for o in items if o['category']=='plate']
    if len(destinations)!=1:
        raise ValueError('ambiguous destination')
    return dict(task=task,scene=scene['latest_state_version'],base=revision,objects=items,
                destination=destinations[0],remaining=[i for i in ids if i not in destinations and i not in done],
                tcp=scene['robot'].get('tcp_position_m'),step=scene['latest_device_step'],
                observed=scene['latest_perception_step'],stability='unknown until plan')


def instruction(state):
    return json.dumps(dict(
        instruction='Return only JSON. Order every remaining ID exactly once. Consider space, stability, drift and motion. First ID is active. Copy segment exactly. No invented measurements.',
        schema=dict(task=state['task'],scene=state['scene'],base=state['base'],
                    destination=state['destination'],order=state['remaining'],reason='give reason',
                    acceptance='supported_by',segment=contract())))


def motion(field, guard='target_reached', name='p'):
    return f"""
    waypoint = {name}['{field}']
    m = await sdk.robot.move_tip(position_m=waypoint['position_m'],orientation_xyzw=waypoint['orientation_xyzw'],speed_scale=waypoint['speed_scale'])
    if not m.get('{guard}'):
        return {{'stage':'{field}'}}"""


def optional(field,name='p'):
    return f"\n    if {name}.get('{field}'):" + motion(field,name=name).replace('\n','\n    ')


PREFIX = """async def main(sdk, apps):
    sid = SOURCE
    dst = DESTINATION
    plan = await sdk.grasp.plan(object_id=sid,destination_object_id=dst)
    if plan.get('status') != 'PASS':
        return {'stage':'plan'}
    p = plan['operation_plan']""" + optional('approach_via') + motion('approach') + motion('contact') + """
    await sdk.robot.snapshot()
    close = await sdk.robot.set_gripper(opening=0.0,settle_steps=p['close_steps'])
    if not close.get('command_completed'):
        return {'stage':'close'}
    await sdk.robot.snapshot()
    p = close.get('refreshed_plan') or p""" + motion('inspection','command_completed') + """
    held = await sdk.evidence.verify(effect='payload_held',object_id=sid)
    if held.get('status') == 'FAIL':
        return {'stage':'held'}"""

CARRY = optional('clearance') + motion('transit') + """
    if p.get('place_on_support'):""" + motion('release').replace('\n','\n    ')

OPEN = """
    opened = await sdk.robot.set_gripper(opening=1.0,settle_steps=p['open_steps'])
    if not opened.get('target_reached'):
        return {'stage':'open'}""" + optional('plate_retreat','opened') + """
    f = await sdk.robot.snapshot()
    support = await sdk.evidence.verify(effect='supported_by',object_id=sid,destination_object_id=dst,artifact_id=f['artifact_id'])
    return {'stage':'support','evidence':support}"""


def bind(source,sid,dst):
    tree=ast.parse(source)
    for node,value in zip(tree.body[0].body[:2],(sid,dst)):
        node.value=ast.Constant(value)
    return ast.unparse(tree)


def validate(proposal,state,role):
    expected=json.loads(instruction(state))['schema']
    if role!='root' or not isinstance(proposal,dict) or set(proposal)!=set(expected):
        raise ValueError('invalid authority or schema')
    if any(proposal[k]!=v or type(proposal[k])!=type(v) for k,v in expected.items()
           if k not in ('reason','order')):
        raise ValueError('changed contract')
    order=proposal['order']
    if (not isinstance(order,list) or not order or not all(isinstance(k,str) for k in order)
            or sorted(order)!=sorted(state['remaining']) or not isinstance(proposal['reason'],str)
            or not proposal['reason'].strip()):
        raise ValueError('invalid remaining goals')
    return bind(PREFIX+CARRY+OPEN,order[0],state['destination'])


def dry_run(kernel,proposal,state,role):
    source=validate(proposal,state,role)
    graph=compile_graph(source,kernel.catalog.describe(),())
    for node in graph['nodes'].values():
        if node['kind']=='call':
            kernel.scheduler.permissions.check(kernel.catalog.get(node['capability_id']))
    return dict(schema_valid=True,compiled=True,static_permissions=True,
                runtime_admission='not_evaluated',source=source,graph=graph)

"""Build a read-only observation policy from the previous execution's exact App bindings."""
import ast
from agentic.execution.policy import dotted
from agentic.sdk.errors import AgenticError

OBSERVATIONS = ('robot.get_joint_state','robot.arm_pose','robot.gripper_state','robot.snapshot','robot.point_cloud')
READ_ONLY = set(OBSERVATIONS) | {'robot.status','robot.model','robot.transform_points','robot.pixel_to_base'}

def bindings(source):
    from agentic.execution.policy import validate
    result=[]
    tree=validate(source)
    if any(isinstance(node,(ast.If,ast.BoolOp)) or isinstance(node,ast.Compare) and len(node.ops)>1
           for node in ast.walk(tree)):
        raise AgenticError('reconcile','Conditional effects require review before replanning')
    for expr in ast.walk(tree):
        if not isinstance(expr,ast.Call) or dotted(expr.func)=='len':
            continue
        if dotted(expr.func)!='apps.run' or len(expr.args)!=1:
            raise AgenticError('reconcile','Recovery requires individually inspectable App calls')
        try:
            name=ast.literal_eval(expr.args[0])
            args={k.arg:ast.literal_eval(k.value) for k in expr.keywords}
        except (ValueError,TypeError):
            raise AgenticError('reconcile','Dynamic App bindings need operator inspection') from None
        if not isinstance(name,str):
            raise AgenticError('reconcile','Unresolved App identity')
        result.append((name,args))
    return result


def observation_source(child, apps, names):
    if not {'robot.arm_pose','robot.gripper_state'} <= names or not set(OBSERVATIONS[3:]) & names:
        raise AgenticError('reconcile','Pose, gripper and scene observation required')
    lines=['async def main(sdk, apps):']
    available=[n for n in OBSERVATIONS if n in names]
    for n in available:
        lines.append('    '+n.split('.')[1]+' = await sdk.'+n+'()')
    calls=child.get('inspection_bindings') or bindings(child['source'])
    if not calls:
        raise AgenticError('reconcile','No inspectable physical effects')
    for name,args in calls:
        mode=apps.get(name,{}).get('execution',{}).get('inspection_mode')
        if not mode:
            raise AgenticError('reconcile','App does not declare a read-only inspection mode')
        args={**args,'mode':mode}
        params=''.join(', '+k+'='+repr(v) for k,v in args.items())
        lines.append('    await apps.run('+repr(name)+params+')')
    lines.append('    return {'+', '.join(repr(n)+': '+n.split('.')[1] for n in available)+'}')
    return '\n'.join(lines)


def evidenced(report, receipt):
    result=receipt['result']
    observed=set()
    for op in report.get('operations',[]):
        if (op['state']=='succeeded' and op.get('app_call')==receipt['app_id']
                and op.get('source_node')==receipt['source_node'] and op['capability'] in READ_ONLY):
            value=op.get('result')
            if isinstance(value,dict) and value.get('artifact_id'):
                observed.add(value['artifact_id'])
            observed.add(op['id'])
    refs=result['evidence_refs']
    return bool(refs and result.get('verifier') and set(refs)<=observed)

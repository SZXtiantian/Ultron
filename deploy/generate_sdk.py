"""Generate public domain types/methods from sdk/contracts.py. Run from repository root."""
from pathlib import Path
import ast
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from agentic.sdk.contracts import CONTRACTS

NAMES={'robot.plan_arm_move':'ArmPlan','robot.plan_relative_move':'ArmPlan',
       'robot.snapshot':'SnapshotResult','llm.chat':'ChatResult'}

def pascal(name):return ''.join(x.capitalize() for x in name.split('_'))
def typename(s):
    if 'oneOf' in s:return ' | '.join(dict.fromkeys(typename(v) for v in s['oneOf']))
    if 'const' in s:return type(s['const']).__name__
    t=s.get('type')
    if t=='array':return 'list['+typename(s.get('items',{}))+']'
    if t=='object' and s.get('properties'):
        values={typename(v) for v in s['properties'].values()}
        if len(values)==1:return 'dict[str, '+next(iter(values))+']'
    return {'object':'dict[str, Any]','number':'float','integer':'int','boolean':'bool','string':'str','null':'None'}.get(t,'Any')

def properties(s):
    variants=s.get('oneOf',[s]);props={};required=None
    for v in variants:
        props.update(v.get('properties',{}));keys=set(v.get('required',()))
        required=keys if required is None else required&keys
    return props,required or set()

def generate():
    outputs={}
    for domain in ('robot','llm','system','memory'):
        head='"""Generated from sdk/contracts.py by deploy/generate_sdk.py; do not edit."""\n'
        types=head+'from dataclasses import dataclass,field\nfrom typing import Any\nfrom agentic.sdk.types import Request,Result\n\n'
        client=head+'from typing import Any\nfrom agentic.sdk.invocation import Call,Method\nfrom agentic.sdk.contracts import CONTRACTS\nfrom .types import *\n\nclass '+domain.upper().replace('ROBOT','Robot').replace('SYSTEM','System').replace('MEMORY','Memory')+'SDK:\n    def __init__(self,channel):self._channel=channel\n'
        seen=set()
        for name,c in CONTRACTS.items():
            if not name.startswith(domain+'.'):continue
            method=name.split('.')[1];request=pascal(method)+'Request';result=NAMES.get(name,pascal(method)+'Result')
            for cls,base,schema in [(request,'Request',c.input_schema),(result,'Result',c.output_schema)]:
                if cls in seen:continue
                seen.add(cls);props,required=properties(schema)
                if cls=='ArmPlan':
                    required-= {'orientation_error_deg','orientation_tolerance_deg'}
                types+='@dataclass(frozen=True,kw_only=True)\nclass '+cls+'('+base+'):\n'
                if not props:types+='    pass\n'
                for key,value in props.items():
                    annotation=typename(value)
                    if key in required:default=''
                    elif base=='Request' and 'default' in value:default=' = '+repr(value['default'])
                    else:
                        if 'None' not in annotation.split(' | '):annotation+=' | None'
                        default=' = field(default=None,metadata={"omit_none":True})'
                    types+='    '+key+': '+annotation+default+'\n'
                types+='\n'
            props,required=properties(c.input_schema);params=[];args=[]
            for key,value in props.items():
                annotation=typename(value);default=''
                if key not in required:
                    if 'default' in value:default='='+repr(value['default'])
                    else:annotation+=' | None';default='=None'
                params.append(key+':'+annotation+default);args.append(key+'='+key)
            # Required arguments precede defaults in the callable signature.
            params.sort(key=lambda p:'=' in p)
            if name=='llm.chat':params+=['*','timeout:float | None=None']
            signature=', '.join(['self']+params)
            client+='\n    def '+method+'('+signature+')->Call['+result+']:\n'
            client+='        return Call(\n            self._channel,\n            Method(CONTRACTS['+repr(name)+'], '+request+', '+result+'),\n            '+request+'('+', '.join(args)+'),\n'+('            timeout=timeout,\n' if name=='llm.chat' else '')+'        )\n'
        outputs['agentic/sdk/'+domain+'/types.py']=types
        client=client.replace('from .types import *','from .types import (\n'+''.join('    '+name+',\n' for name in sorted(seen))+')')
        outputs['agentic/sdk/'+domain+'/client.py']=client
        outputs['agentic/sdk/'+domain+'/__init__.py']='"""Public '+domain+' SDK."""\nfrom .client import '+domain.upper().replace('ROBOT','Robot').replace('SYSTEM','System').replace('MEMORY','Memory')+'SDK\n'
    return {path:source.rstrip()+'\n' for path,source in outputs.items()}

if __name__=='__main__':
    outputs=generate()
    if '--check' in sys.argv:
        stale=[p for p,s in outputs.items() if not (ROOT/p).exists() or (ROOT/p).read_text(encoding='utf-8')!=s]
        if stale:raise SystemExit('Generated SDK is stale: '+', '.join(stale))
    else:
        for p,s in outputs.items():
            (ROOT/p).parent.mkdir(parents=True,exist_ok=True)
            (ROOT/p).write_text(s,encoding='utf-8',newline='\n')

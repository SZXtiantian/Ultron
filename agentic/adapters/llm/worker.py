"""Trusted model transport process; close its process group to abort local I/O."""
import json,sys
from pathlib import Path
from agentic.config import Config
from agentic.adapters.llm.completions import Completions
from agentic.sdk.errors import AgenticError

def main():
    value=json.loads(sys.stdin.buffer.read(1024*1024))
    def emit(event):print(json.dumps(event,ensure_ascii=False),flush=True)
    try:
        callback=(lambda text:emit({'delta':text})) if value.get('stream') else None
        config=Config(Path(value['root']))
        verification = value.get('verification', False)
        if value.get('backend')=='local_vision':
            from agentic.adapters.llm.local_vision import complete
            emit({'result':complete(config,value['messages'],value.get('max_tokens'),verification=verification)})
            return
        result=Completions(config)._request(value['messages'],callback,root_plan=value.get('root_plan',False),json_mode=value.get('json_mode',False),max_tokens=value.get('max_tokens'),verification=verification)
        emit({'result':result})
    except AgenticError as error:emit({'error':error.to_dict()})
if __name__=='__main__':main()

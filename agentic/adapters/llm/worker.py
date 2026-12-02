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
        result=Completions(Config(Path(value['root'])))._request(value['messages'],callback,json_mode=value.get('json_mode',False))
        emit({'result':result})
    except AgenticError as error:emit({'error':error.to_dict()})
if __name__=='__main__':main()

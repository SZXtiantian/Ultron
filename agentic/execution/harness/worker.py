"""One synchronous SDK client per supervised process. No user-defined plugins."""
import json
import os
import sys
from pathlib import Path

from isolation import restrict
from deepseek_harness import DeepSeekHarness


def send(**data):
    print(json.dumps(data), flush=True)


def serve():
    src, node, session, mode = sys.argv[1:]
    root = Path.cwd()
    work = root/'work'
    restrict(root, [src, node, '/usr', sys.prefix])
    with DeepSeekHarness(dsh_bin=src+'/apps/cli/lib/bin.js', cwd=str(work),
                         dsh_home=str(root/'home'), profile='sdk-minimal',
                         patches=(str(root/'profile.yml'),), request_timeout_seconds=12) as app:
        handle = app.resume_session(session) if mode == 'resume' else app.start_session(session)
        send(pid=app.client._proc.pid, session=session)
        for line in sys.stdin:
            result = handle.run(json.loads(line))
            if result.finish_reason != 'completed':
                send(session=session, sdk_finish=result.finish_reason)
                continue
            entry = next(e for e in map(json.loads,(work/'calls.jsonl').read_text().splitlines()[::-1]) if e['session']==session)
            if entry != dict(session=session, tools=[]):
                raise RuntimeError('unexpected provider scope')
            reply = result.final_response
            if (work/'deliveries.jsonl').exists():
                request = json.loads(json.loads(line))
                response = json.loads((work/'deliveries.jsonl').read_text().splitlines()[-1])
                if request['id'] != response['id']:
                    raise RuntimeError('stale response')
                reply = response
            send(reply=reply, **entry)


if __name__ == '__main__':
    serve()

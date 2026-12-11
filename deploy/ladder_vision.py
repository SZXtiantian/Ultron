"""Own the optional local VLM for one LADDER device session."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import signal
import subprocess
import time
from urllib import request
from urllib.parse import urlsplit

try:
    import tomllib
except ImportError:
    import tomli as tomllib


@contextmanager
def vision_service(runtime, log_directory):
    with (runtime/'config/agentic.toml').open('rb') as config:
        settings = tomllib.load(config).get('vision', {})
    if (not settings.get('enabled') or settings.get('provider') == 'llm'
            or not settings.get('server_executable')):
        yield
        return
    url = urlsplit(settings['base_url'])
    if url.scheme!='http' or url.hostname!='127.0.0.1' or not url.port or url.path.rstrip('/')!='/v1':
        raise ValueError('Managed vision needs a loopback /v1 endpoint with an explicit port')
    model = settings['model']
    opener = request.build_opener(request.ProxyHandler({}))

    def ready():
        try:
            with opener.open(settings['base_url'].rstrip('/')+'/models',timeout=1) as reply:
                return model in [m['id'] for m in json.load(reply)['data']]
        except OSError:
            return False

    if ready():
        yield
        return
    exe = Path(settings['server_executable']).resolve(strict=True)
    weights = Path(settings['weights']).resolve(strict=True)
    env = {**os.environ, 'PATH':str(exe.parent)+os.pathsep+os.environ['PATH'],
           'HF_HUB_OFFLINE':'1','TRANSFORMERS_OFFLINE':'1','VLLM_NO_USAGE_STATS':'1',
           'OMP_NUM_THREADS':'2','OPENBLAS_NUM_THREADS':'1'}
    args = [str(exe),'serve',str(weights),'--host',url.hostname,'--port',str(url.port),
            '--served-model-name',model,'--max-model-len','16384','--max-num-seqs','1',
            '--gpu-memory-utilization','0.60','--limit-mm-per-prompt','{"image":1,"video":0}',
            '--skip-mm-profiling','--mm-processor-cache-gb','0','--enforce-eager',
            '--attention-backend','FLASH_ATTN','--generation-config','vllm']
    with (log_directory/'vision.log').open('w') as log:
        process = subprocess.Popen(args,env=env,start_new_session=True,stdout=log,stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic()+300
            while not ready():
                if process.poll() is not None or time.monotonic()>=deadline:
                    raise RuntimeError('Local vision endpoint failed to start; see vision.log')
                time.sleep(.5)
            yield
        finally:
            if process.poll() is None:
                os.killpg(process.pid,signal.SIGTERM)
                try:
                    process.wait(15)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid,signal.SIGKILL)
                    process.wait()

"""Start the existing benchmark server and export the simulated robot to Ultron."""
from contextlib import ExitStack, contextmanager
from pathlib import Path
import argparse
import fcntl
import json
import os
import signal
import socket
import subprocess
import sys
import time
import uuid

sys.path.insert(0, '/root/1_ladder_sota/scripts/gpt_qwen')
from experiment import SUITE, env, target

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src/Ultron/deploy"))
from ladder_vision import vision_service

@contextmanager
def process(name, args, config, out, log):
    files = target(name)
    with (out/(log+'.log')).open('w') as stream:
        child = subprocess.Popen([str(files.with_suffix('')), *args], cwd=files/'_main', env=config,
                                 stdout=stream, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            yield child
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(8)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait()

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--layout',type=int,default=2,choices=range(24))
    ap.add_argument('--task',default='all2_plate')
    opt=ap.parse_args()
    runtime=ROOT/'runtime'
    folder=time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())+'-'+opt.task+'-'+uuid.uuid4().hex[:6]
    out=ROOT/'runs'/folder
    with (runtime/'var/run/device.lock').open('a') as lock, ExitStack() as stack:
        fcntl.flock(lock, fcntl.LOCK_EX|fcntl.LOCK_NB)
        (runtime/'var/run/ladder-device.sock').unlink(missing_ok=True)
        out.mkdir(mode=0o700)
        stack.enter_context(vision_service(runtime, out))
        (ROOT/'runs/current').write_text(str(out))
        print(out,flush=True)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0))
            port=str(sock.getsockname()[1])
        import sys
        runfiles=target('robots/simpler/simpler_server')
        sys.path.insert(0,str(runfiles/'_main'))
        sys.path.extend(str(p) for p in runfiles.glob('*transforms3d*/site-packages'))
        from ladder.components.inference.robots.simpler.composition.specs import SPECS
        spec=next((item for item in SPECS if item.name==opt.task),None)
        if spec is None:raise ValueError("Unregistered composition task "+opt.task)
        e=env(0)
        # Use the same installed LADDER build for the plugin and its reference host.
        e["ULTRON_LADDER_GPT_RUNFILES"]=str(target('models/gpt_policy/run_model'))
        e["ULTRON_LADDER_HORIZON"]=str(spec.max_steps)
        gl=Path('/root/0_common/envs/gl-runtime/usr/lib/x86_64-linux-gnu')
        if gl.is_dir():
            e['LD_LIBRARY_PATH']=str(gl)+os.pathsep+e.get('LD_LIBRARY_PATH','')
        for key in ('VLM_MODEL','VLM_BASE_URL','VLM_API_KEY','PYTHONPATH'):
            e.pop(key,None)
        e.update(ULTRON_NATIVE_RUNTIME=str(runtime),ULTRON_NATIVE_RUN=str(out),ENV_NAME=opt.task,
                 CKPT_NAME='ultron_sdk',SESSION_NAME='ultron_device',COST_TRACK_PATH=str(out/'model-usage.jsonl'))
        sim=['--config',SUITE+'robots/simpler/configs/widowx_composition.yaml','--env_config.env_name',opt.task+'-v0',
             '--env_config.n_envs','1','--init_range_config.object_episode_range',str([opt.layout,opt.layout+1]).replace(' ',''),
             '--env_config.publish_depth','True','--env_config.expose_privileged','False','--request_listener_config.req_rep_server_config.port',port]
        client=['--config',SUITE+'models/plugin/configs/simpler/agent.yaml','--policy_config.system',str(ROOT/'ladder_device.py')+':LadderHardware',
                '--runner_config.env_config.port',port,'--runner_config.recorder_config.video_enabled','True',
                '--runner_config.recorder_config.output_path',str(out/'rec')]
        server=stack.enter_context(process('robots/simpler/simpler_server',sim,e,out,'sim'))
        end=time.monotonic()+180
        while 'Starting ZMQ request reply server' not in (out/'sim.log').read_text(errors='replace'):
            if server.poll() is not None or time.monotonic()>end:
                raise RuntimeError('simulator did not start')
            time.sleep(.4)
        worker=stack.enter_context(process('models/plugin/run_model',client,e,out,'client'))
        end=time.monotonic()+1800
        while worker.poll() is None:
            if server.poll() is not None or time.monotonic()>end:
                raise RuntimeError('device worker timed out or simulator stopped')
            time.sleep(.5)
        if worker.returncode:
            raise RuntimeError('device worker failed')
        # The official RGB recorder streams the reset image and each returned public camera frame.
        # No scorer files or task labels are passed to the runtime.
        videos=list((out/'rec').glob('*/main.mp4'))
        if len(videos)==1 and not (out/'finish').exists():
            os.link(videos[0],out/'terminal-camera.mp4')
if __name__=='__main__':
    main()

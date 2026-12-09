"""Explicit ROS setup chain and bounded read-only discovery in an isolated child."""
import asyncio
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
from agentic.sdk.errors import AgenticError

PROBE = '''import json
import time
import uuid
import rclpy
rclpy.init()
node = rclpy.create_node("agentic_probe_"+uuid.uuid4().hex[:12])
try:
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        rclpy.spin_once(node, timeout_sec=0.1)
    own = (node.get_name(), node.get_namespace())
    nodes = sorted(set(tuple(item) for item in node.get_node_names_and_namespaces()) - {own})
    print(json.dumps({"backend":"ros", "simulated":False, "read_only":True, "nodes":nodes, "discovery_seconds":2.0}))
finally:
    node.destroy_node()
    rclpy.shutdown()
'''


class RosBackend:
    def __init__(self, config):
        self.config = config

    async def status(self):
        job=asyncio.create_task(asyncio.to_thread(self.probe))
        try:return await asyncio.shield(job)
        except asyncio.CancelledError:
            await asyncio.gather(job,return_exceptions=True)
            raise

    def probe(self):
        return self.run(PROBE)

    def run(self, program, payload=None, timeout=8):
        if os.name == "nt":
            raise AgenticError("ros_platform", "ROS backend requires a Linux ROS environment")
        setup = self.config.ros.get("setup", [])
        if not isinstance(setup, list) or not setup or any(not isinstance(p, str) or not Path(p).is_absolute() or not Path(p).is_file() or not p.endswith(".bash") for p in setup):
            raise AgenticError("ros_setup", "Configure existing absolute ROS setup.bash files")
        env = dict(os.environ)
        for name in ("BASH_ENV", "ENV", "ZDOTDIR", "VIRTUAL_ENV", "PYTHONHOME", self.config.llm.get("api_key_env", "AGENTIC_LLM_API_KEY")):
            env.pop(name, None)
        python = self.config.ros.get("python", "/usr/bin/python3")
        if not isinstance(python, str) or not PurePosixPath(python).is_absolute() or '\x00' in python:
            raise AgenticError("ros_config", "ros.python must be an absolute Linux Python interpreter path")
        env["AGENTIC_ROS_PYTHON"] = python
        domain = self.config.ros.get("domain_id", 0)
        if isinstance(domain, bool) or not isinstance(domain, int) or not 0 <= domain <= 232:
            raise AgenticError("ros_config", "Invalid ROS domain ID")
        env["AGENTIC_ROS_DOMAIN"] = str(domain)
        rmw = self.config.ros.get("rmw", "")
        if rmw:
            env["AGENTIC_ROS_RMW"] = rmw
        command = ('for setup in "$@"; do source "$setup" >/dev/null || exit; done; '
                   'export ROS_DOMAIN_ID="$AGENTIC_ROS_DOMAIN"; '
                   'if [ -n "$AGENTIC_ROS_RMW" ]; then export RMW_IMPLEMENTATION="$AGENTIC_ROS_RMW"; fi; '
                   'exec "$AGENTIC_ROS_PYTHON" -s -c "$AGENTIC_ROS_PROBE"')
        env["AGENTIC_ROS_PROBE"] = program
        env['EGL_PLATFORM'] = 'surfaceless'
        try:
            done = subprocess.run(["/bin/bash", "--noprofile", "--norc", "-c", command, "agentic-ros", *setup],
                                  env=env, input=json.dumps(payload) if payload is not None else None,
                                  capture_output=True, text=True, timeout=timeout)
            if done.returncode:
                raise AgenticError("ros_unavailable", "ROS setup or rclpy probe failed; verify configured environment")
            result = json.loads(done.stdout)
            if isinstance(result, dict) and "ok" in result:
                if not result["ok"]:
                    raise AgenticError(result["error"]["code"], result["error"]["message"],result['error'].get('details'))
                return result["result"]
            return result
        except (subprocess.TimeoutExpired, OSError, ValueError):
            details={'command_may_have_been_sent':True,'stage':'worker_transport_unknown'} if isinstance(payload,dict) and payload.get('operation') in ('motion','command') else None
            raise AgenticError("ros_unavailable", "ROS worker timed out or returned invalid output",details) from None

"""Explicit, single-root configuration. Never sources user shell startup files."""
import math
import os
from pathlib import Path
import secrets
import shutil
import sys

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

from agentic.sdk.errors import AgenticError


DEFAULT = '''[kernel]
port = 0
call_timeout = 30
task_timeout = 300
scheduling = "fifo"
max_workers = 4
max_tasks = 64
queue_timeout = 300
cleanup_timeout = 8

[client]
default_mode = "chat"
context_chars = 96000
context_tokens = 64000
output_tokens = 8192
memory_retrieval = true

[robot]
backend = "mock"
allow_motion = false
require_motion_confirmation = true

[llm]
base_url = "https://api.deepseek.com/v1"
model = ""
api_key_env = "AGENTIC_LLM_API_KEY"
json_mode = true
timeout = 60

[ros]
setup = []
python = "/usr/bin/python3"
domain_id = 0
rmw = ""
'''


def private_write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
    if os.name != "nt":
        path.chmod(0o600)


def initialize(root: Path):
    if root.expanduser().is_symlink():
        raise AgenticError("invalid_root", "Deployment root cannot be a symlink")
    root = root.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    for name in ("config", "apps", "skills/sdk", "skills/app", "var/data", "var/cache",
                 "var/log", "var/run", "var/tasks", "var/context"):
        directory = root / name
        if directory.is_symlink() or any(p.is_symlink() for p in directory.parents if p != root and p.is_relative_to(root)):
            raise AgenticError("invalid_root", f"Managed directory is a symlink: {name}")
        directory.mkdir(parents=True, exist_ok=True)
        if not directory.resolve().is_relative_to(root):
            raise AgenticError("invalid_root", "Managed directory escapes deployment root")
    config = root / "config/agentic.toml"
    if config.is_symlink():
        raise AgenticError("invalid_root", "Configuration cannot be a symlink")
    if not config.exists():
        private_write(config, DEFAULT)
    resources = Path(sys.prefix) / "share/agentic"
    if not resources.is_dir():
        resources = Path(__file__).resolve().parents[1]
    for name in ("apps", "skills"):
        source = resources / name
        if source.is_dir() and source.resolve() != (root / name).resolve():
            for entry in source.rglob("*"):
                if entry.is_file() and not entry.is_symlink() and entry.name != ".gitkeep" and "__pycache__" not in entry.parts:
                    target = root / name / entry.relative_to(source)
                    if not target.exists():
                        if any(p.is_symlink() for p in [target, *target.parents] if p.is_relative_to(root) and p != root):
                            raise AgenticError("invalid_root", "Built-in extension path is a symlink")
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(entry, target)
    return root


class Config:
    def __init__(self, root: Path):
        self.root = root.expanduser().resolve()
        path = self.root / "config/agentic.toml"
        if not path.is_file():
            raise AgenticError("not_initialized", "Run agentic --root PATH init first")
        with path.open("rb") as stream:
            self.raw = tomllib.load(stream)
        self.kernel = self.raw.get("kernel", {})
        self.robot = self.raw.get("robot", {})
        self.llm = self.raw.get("llm", {})
        self.vision = self.raw.get("vision", {})
        self.ros = self.raw.get("ros", {})
        self.client = self.raw.get("client", {})
        if not all(isinstance(section, dict) for section in (self.kernel, self.robot, self.llm, self.ros, self.client, self.vision)):
            raise AgenticError("config", "Configuration sections must be TOML tables")
        if type(self.vision.get('enabled',False)) is not bool:
            raise AgenticError('config','vision.enabled must be boolean')
        if type(self.client.get('memory_retrieval',True)) is not bool:raise AgenticError('config','client.memory_retrieval must be boolean')
        if self.client.get('default_mode','chat') not in {'chat','task'}:
            raise AgenticError('config','client.default_mode must be chat or task')
        if self.kernel.get('scheduling','fifo') not in {'fifo','fair'}:raise AgenticError('config','scheduling must be fifo or fair')
        for name,default,low,high in [('max_workers',4,1,32),('max_tasks',64,1,1024),('queue_timeout',300,1,86400),('cleanup_timeout',8,1,120)]:
            value=self.kernel.get(name,default)
            if type(value)is not int or not low<=value<=high:raise AgenticError('config','Invalid kernel.'+name)
        from agentic.kernel.queues import configuration
        configuration(self.kernel.get('queues'),self.kernel.get('scheduling','fifo'))
        from agentic.kernel.requests import capacities
        capacities(self.kernel.get('resources',{}))
        for name,default,low in [('context_tokens',64000,8192),('output_tokens',8192,1024)]:
            value=self.client.get(name,default)
            if type(value)is not int or not low<=value<=1000000:raise AgenticError('config','Invalid client.'+name)
        if self.client.get('output_tokens',8192)>=self.client.get('context_tokens',64000):raise AgenticError('config','Output budget must be smaller than total context')
        if not isinstance(self.llm.get('json_mode',True),bool):
            raise AgenticError('config','llm.json_mode must be boolean')
        if not isinstance(self.llm.get('use_env_proxy',True),bool):
            raise AgenticError('config','llm.use_env_proxy must be boolean')
        budget=self.client.get('context_chars',24000)
        if isinstance(budget,bool) or not isinstance(budget,int) or not 4096<=budget<=200000:
            raise AgenticError('config','client.context_chars must be between 4096 and 200000')
        if not isinstance(self.robot.get("allow_motion", False), bool):
            raise AgenticError("config", "robot.allow_motion must be a boolean")
        if not isinstance(self.robot.get("require_motion_confirmation", True), bool):
            raise AgenticError("config", "robot.require_motion_confirmation must be a boolean")
        if self.robot.get("backend", "mock") not in {"mock", "ros", "ladder"}:
            raise AgenticError("config", "robot.backend must be mock, ros or ladder")
        for value in (self.call_timeout, self.task_timeout, self.llm_timeout):
            if not math.isfinite(value) or value <= 0 or value > 86400:
                raise AgenticError("config", "Timeout must be finite and between 0 and 86400 seconds")
        if not 0 <= self.port <= 65535:
            raise AgenticError("config", "Invalid kernel port")

    @property
    def port(self):
        return int(self.kernel.get("port", 0))

    @property
    def call_timeout(self):
        return float(self.kernel.get("call_timeout", 30))

    @property
    def task_timeout(self):
        return float(self.kernel.get("task_timeout", 120))

    @property
    def llm_timeout(self):
        return float(self.llm.get("timeout", 60))

    def api_key(self):
        name = self.llm.get("api_key_env", "AGENTIC_LLM_API_KEY")
        if os.environ.get(name):
            return os.environ[name]
        path = self.root / "config/secrets.env"
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip() and not line.lstrip().startswith("#"):
                    key, separator, value = line.partition("=")
                    if separator and key.strip() == name:
                        return value.strip()
        return ""


def new_token():
    return secrets.token_urlsafe(32)

from agentic.protocol.codec import to_data
"""Flat trusted Apps and non-executable Skills. No recursive discovery."""
from contextvars import ContextVar
import importlib.util
from pathlib import Path
import re
import inspect
import json
import sys
from agentic.config import tomllib
from agentic.sdk.errors import AgenticError
from agentic.config import private_write

_active_app = ContextVar("active_app", default=None)
ID = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")


class AppContext:
    """Trusted App configuration, artifacts and private state; not an LLM tool."""
    def __init__(self,root,app_id):self.root,self.app_id=Path(root).resolve(),app_id

    def checked(self,path):
        path=Path(path)
        if not path.is_absolute():path=self.root/path
        if not path.resolve().is_relative_to(self.root) or any(p.is_symlink() for p in [path,*path.parents] if p.is_relative_to(self.root)):
            raise AgenticError('app_path','App path escapes root or uses a symlink')
        return path

    def config(self):
        defaults=self.checked(self.root/'apps'/self.app_id/'defaults.toml')
        user=self.checked(self.root/'config/apps'/(self.app_id+'.toml'))
        result={}
        for path in (defaults,user):
            if path.is_file():
                with path.open('rb') as stream:result.update(tomllib.load(stream))
        return result

    def state_path(self,key):
        if not re.fullmatch('[0-9a-f]{32}',key):raise AgenticError('app_state','Invalid App state ID')
        return self.checked(self.root/'var/data/apps'/self.app_id/(key+'.json'))

    def save(self,key,value):
        from agentic.sdk.schema import json_copy
        private_write(self.state_path(key),json.dumps(json_copy(value),ensure_ascii=False,indent=2))

    def load(self,key):
        try:return json.loads(self.state_path(key).read_text(encoding='utf-8'))
        except (OSError,ValueError):raise AgenticError('app_state','App plan not found or unreadable') from None

    def artifact(self,path):
        path=self.checked(path)
        if not path.resolve().is_relative_to(self.root/'var/data') or not path.is_file() or path.stat().st_size>16*1024*1024:
            raise AgenticError('app_artifact','Invalid or oversized App input artifact')
        return path


def direct_directories(path):
    if not path.exists():
        return []
    if path.is_symlink():
        raise AgenticError("extension", "Extension roots cannot be symlinks")
    directories = []
    for child in sorted(path.iterdir()):
        if child.is_symlink():
            raise AgenticError("extension", "Extension links are not allowed")
        if child.is_dir() and child.name != "__pycache__":
            directories.append(child)
    return directories


class Apps:
    def __init__(self, root, sdk):
        self.root, self.sdk = Path(root), sdk
        self.entries = {}
        for folder in direct_directories(self.root / "apps"):
            manifest = folder / "app.toml"
            if not manifest.is_file():
                raise AgenticError("app_manifest", f"Missing manifest: {folder.name}")
            with manifest.open("rb") as stream:
                value = tomllib.load(stream)
            if not {"id","description","parameters"}<=set(value) or set(value)-{"id","description","parameters","optional_parameters"} or value["id"] != folder.name or not ID.fullmatch(folder.name):
                raise AgenticError("app_manifest", "Invalid App identity or unsupported manifest field")
            if not isinstance(value["description"], str) or not isinstance(value["parameters"], list) or any(not isinstance(x, str) for x in value["parameters"]):
                raise AgenticError("app_manifest", "Invalid App description or parameter names")
            optional=value.get('optional_parameters',[])
            if not isinstance(optional,list) or any(not isinstance(x,str) for x in optional) or set(optional)&set(value['parameters']):
                raise AgenticError('app_manifest','Invalid optional App parameters')
            if 'context' in set(optional)|set(value['parameters']):raise AgenticError('app_manifest','context is supplied only by the runtime')
            entry = folder / "main.py"
            if entry.is_symlink() or not entry.is_file():
                raise AgenticError("app_manifest", "App requires a regular main.py")
            self.entries[value["id"]] = (value, entry)

    def catalog(self):
        return [value for value, _ in self.entries.values()]

    async def run(self, app_id, **params):
        if _active_app.get() is not None:
            raise AgenticError("nested_app", "Apps cannot invoke Apps")
        if app_id not in self.entries:
            raise AgenticError("unknown_app", f"App unavailable: {app_id}")
        manifest, path = self.entries[app_id]
        if set(manifest['parameters'])-set(params) or set(params)-(set(manifest['parameters'])|set(manifest.get('optional_parameters',[]))):
            raise AgenticError("arguments", "App parameters do not match its manifest")
        name='agentic_installed_app_'+app_id
        spec = importlib.util.spec_from_file_location(name,path,submodule_search_locations=[str(path.parent)])
        module = importlib.util.module_from_spec(spec)
        token = _active_app.set(app_id)
        try:
            sys.modules[name]=module
            spec.loader.exec_module(module)
            if 'context' in inspect.signature(module.run).parameters:
                return to_data(await module.run(self.sdk,context=AppContext(self.root,app_id),**params))
            return await module.run(self.sdk, **params)
        finally:
            for key in list(sys.modules):
                if key==name or key.startswith(name+'.'):sys.modules.pop(key,None)
            _active_app.reset(token)


def skills(root):
    result = []
    for kind in ("sdk", "app"):
        for directory in direct_directories(Path(root) / "skills" / kind):
            path = directory / "SKILL.md"
            if not ID.fullmatch(directory.name) or path.is_symlink() or not path.is_file():
                raise AgenticError("skill", "Skill requires a valid flat ID and regular SKILL.md")
            if list(directory.rglob("SKILL.md")) != [path]:
                raise AgenticError("nested_skill", "A Skill cannot contain another Skill")
            content = path.read_text(encoding="utf-8-sig")
            if len(content.encode()) > 64 * 1024:
                raise AgenticError("skill", "Skill exceeds 64 KiB")
            result.append({"kind": kind, "id": directory.name, "content": content})
    if sum(len(s["content"]) for s in result) > 128 * 1024:
        raise AgenticError("skill", "Total Skill content exceeds prompt budget")
    return result

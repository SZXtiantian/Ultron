"""Flat trusted Apps and non-executable Skills. No recursive discovery."""
from agentic.protocol.codec import to_data
from copy import deepcopy
from agentic.execution.app_config import ID,checked_path,read_manifest,effective_config
from contextvars import ContextVar
from contextlib import asynccontextmanager
import importlib.util
from pathlib import Path
import re
import inspect
import json
import sys
from agentic.sdk.errors import AgenticError
from agentic.config import private_write

_active_app = ContextVar("active_app", default=None)


class AppContext:
    """Trusted App configuration, artifacts and private state; not an LLM tool."""
    def __init__(self,root,app_id,settings=None):self.root,self.app_id,self.settings=Path(root).resolve(),app_id,settings

    def checked(self,path):
        return checked_path(self.root,path)

    def config(self):
        return deepcopy(self.settings) if self.settings is not None else effective_config(self.root,self.app_id)['values']

    @asynccontextmanager
    async def scope(self,sdk,name):
        channel=sdk._channel
        result=await channel._transport.request('begin_scope',app_id=self.app_id,scope_name=name)
        import asyncio
        while (await channel._transport.request('scope_status',scope_id=result['id']))['state']!='acquired':await asyncio.sleep(.05)
        channel.scope=result['id']
        try:yield
        finally:
            channel.scope=None
            try:await channel._transport.request('end_scope',scope_id=result['id'])
            except AgenticError:pass  # Kernel cancellation owns cleanup once credentials are revoked.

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
    def __init__(self, root, sdk, configurations=None):
        self.receipts = []
        self.managed = False
        self.configurations=configurations or {}
        self.root, self.sdk = Path(root), sdk
        self.entries = {}
        for folder in direct_directories(self.root / "apps"):
            value=read_manifest(self.root,folder.name).metadata
            entry = folder / "main.py"
            if entry.is_symlink() or not entry.is_file():
                raise AgenticError("app_manifest", "App requires a regular main.py")
            self.entries[value["id"]] = (value, entry)

    def catalog(self):
        return deepcopy([value for value, _ in self.entries.values()])

    def configuration(self,app_id):
        if app_id not in self.entries:raise AgenticError('unknown_app','App unavailable: '+app_id)
        return effective_config(self.root,app_id)

    async def run(self, app_id, **params):
        if _active_app.get() is not None:
            raise AgenticError("nested_app", "Apps cannot invoke Apps")
        if app_id not in self.entries:
            raise AgenticError("unknown_app", f"App unavailable: {app_id}")
        manifest, path = self.entries[app_id]
        if set(manifest['parameters'])-set(params) or set(params)-(set(manifest['parameters'])|set(manifest.get('optional_parameters',[]))):
            raise AgenticError("arguments", "App parameters do not match its manifest")
        context=AppContext(self.root,app_id,self.configurations.get(app_id))
        context.execution = deepcopy(manifest.get('execution',{}))
        context.config()
        name='agentic_installed_app_'+app_id
        spec = importlib.util.spec_from_file_location(name,path,submodule_search_locations=[str(path.parent)])
        module = importlib.util.module_from_spec(spec)
        token = _active_app.set(app_id)
        channel=getattr(self.sdk,"_channel",None)
        if channel is not None:channel.app_call=app_id
        try:
            sys.modules[name]=module
            spec.loader.exec_module(module)
            from agentic.execution.app_contract import receipt, AppHandoff
            import asyncio
            kwargs = dict(params)
            if 'context' in inspect.signature(module.run).parameters:
                kwargs['context'] = context
            call = module.run(self.sdk, **kwargs)
            contract = manifest.get('execution')
            if contract:
                value = await asyncio.wait_for(call, contract['budget']['max_duration_s'])
            else:
                value = await call
            result = to_data(value)
            if contract and isinstance(result, dict) and 'effect_verified' in result:
                record = receipt(result, manifest, deepcopy(params), getattr(channel, 'source_node', None))
                self.receipts.append(record)
                inspecting = params.get('mode') == contract.get('inspection_mode') and 'inspection_mode' in contract
                if self.managed and not inspecting and result['status'] != 'completed':
                    raise AppHandoff()
            return result
        finally:
            for key in list(sys.modules):
                if key==name or key.startswith(name+'.'):sys.modules.pop(key,None)
            _active_app.reset(token)
            if channel is not None:channel.app_call=None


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

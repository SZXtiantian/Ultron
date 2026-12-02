"""One-turn terminal client; kernel survives between user requests."""
import argparse
import asyncio
import json
import os
import keyword
import sys
import subprocess
import shutil
from pathlib import Path
from agentic.config import Config, initialize
from agentic.execution.runtime import connect, task
from agentic.sdk.errors import AgenticError
from agentic.protocol.transport import Transport
from agentic.cli.presentation import reply, approval_reply, error_reply


def default_root():
    configured = os.environ.get("AGENTIC_HOME")
    if configured:
        return Path(configured)
    environment = Path(sys.prefix)
    deployed = environment.parent
    if environment.name == ".venv" and (deployed / "config/agentic.toml").is_file():
        return deployed
    return Path(".runtime")


def parser():
    cli = argparse.ArgumentParser(prog="agentic")
    cli.add_argument("--root", type=Path, default=default_root())
    cli.add_argument("--json", action="store_true", help="Print raw JSON instead of human-readable replies")
    commands = cli.add_subparsers(dest="command")
    cli.set_defaults(command='chat')
    commands.add_parser("init")
    commands.add_parser("status")
    kernel = commands.add_parser("kernel")
    kernel.add_argument("action", choices=("start", "stop"))
    commands.add_parser("catalog")
    commands.add_parser('tasks',help='List ACBs')
    commands.add_parser('resources',help='Inspect resource leases and quarantine')
    inspect_task=commands.add_parser('task-status');inspect_task.add_argument('acb_id')
    cancel_task=commands.add_parser('cancel');cancel_task.add_argument('acb_id')
    stop_session=commands.add_parser('stop-conversation');stop_session.add_argument('conversation_id')
    reset_resource=commands.add_parser('reset-resource');reset_resource.add_argument('name');reset_resource.add_argument('--verified-stopped',action='store_true')
    call = commands.add_parser("call", help="Call a kernel SDK capability directly, without an LLM or App")
    call.add_argument("capability")
    call.add_argument("--args", default="{}", help="JSON object of capability arguments")
    call.add_argument("--plan-only", action="store_true")
    app = commands.add_parser('app',help='Execute a named App directly without LLM planning')
    app.add_argument('app_id')
    app.add_argument('--args',default='{}')
    app.add_argument('--plan-only',action='store_true')
    app_config=commands.add_parser('app-config',help='Show effective App configuration and value sources without executing the App')
    app_config.add_argument('app_id')
    ask = commands.add_parser("ask")
    ask.add_argument("text")
    ask.add_argument("--plan-only", action="store_true")
    ask.add_argument('--mode',choices=('chat','task'),default='chat')
    run = commands.add_parser("run")
    run.add_argument("file", type=Path)
    run.add_argument("--plan-only", action="store_true")
    chat=commands.add_parser("chat")
    chat.add_argument('--plain',action='store_true',help='Use line input instead of the TUI')
    for command in commands.choices.values():
        command.add_argument('--json', action='store_true', default=argparse.SUPPRESS,
                             help='Print raw JSON instead of human-readable replies')
    return cli


async def execute(args):
    async def approve(operation):
        print('\n' + approval_reply(operation['approval']))
        try:
            answer = await asyncio.to_thread(input, "执行这一次动作？输入 YES 确认，其他输入拒绝：")
        except EOFError:
            return False
        return answer.strip() == "YES"
    if args.command == "init":
        root=initialize(args.root)
        return {"root": str(root), "backend": Config(root).robot.get('backend','mock')}
    config = Config(args.root)
    if args.command=='app-config':
        from agentic.execution.apps import Apps
        return Apps(config.root,None).configuration(args.app_id)
    if args.command in {'tasks','resources','task-status','cancel','stop-conversation','reset-resource'}:
        admin=Transport(await connect(config,start=True))
        if args.command in {'tasks','resources'}:return await admin.request(args.command)
        if args.command=='task-status':return await admin.request('task_status',acb_id=args.acb_id)
        if args.command=='cancel':return await admin.request('cancel_task',acb_id=args.acb_id)
        if args.command=='stop-conversation':return await admin.request('stop_conversation',conversation_id=args.conversation_id)
        return await admin.request('reset_resource',name=args.name,acknowledgement='VERIFIED_STOPPED' if args.verified_stopped else '')
    if args.command in {"status", "catalog", "kernel"}:
        endpoint = await connect(config, start=args.command == "catalog" or (args.command == "kernel" and args.action == "start"))
        method = "catalog" if args.command == "catalog" else "shutdown" if args.command == "kernel" and args.action == "stop" else "health"
        return await Transport(endpoint).request(method)
    if args.command == "call":
        params = json.loads(args.args)
        if not isinstance(params, dict):
            raise AgenticError("arguments", "--args must be a JSON object")
        json.dumps(params, allow_nan=False)
        from agentic.sdk.contracts import CONTRACTS
        contract=CONTRACTS.get(args.capability)
        if contract is None:raise AgenticError('unknown_capability','Unknown SDK method: '+args.capability)
        params=contract.inputs(params)
        keywords=', '.join(key+'='+repr(value) for key,value in params.items())
        source='async def main(sdk, apps):\n    return await '+contract.sdk_method+'('+keywords+')\n'
        return await task(config, script=source, plan_only=args.plan_only, approve=approve)
    if args.command == 'app':
        params=json.loads(args.args)
        if not isinstance(params,dict) or any(not key.isidentifier() or keyword.iskeyword(key) or key.startswith('_') for key in params):
            raise AgenticError('arguments','App arguments must be a JSON object with valid parameter names')
        json.dumps(params,allow_nan=False)
        keywords=''.join(', '+key+'='+repr(value) for key,value in params.items())
        source='async def main(sdk, apps):\n    return await apps.run('+repr(args.app_id)+keywords+')\n'
        return await task(config,script=source,plan_only=args.plan_only,approve=approve)
    if args.command == "run":
        return await task(config, script=args.file.read_text(encoding="utf-8-sig"), plan_only=args.plan_only, approve=approve)


def launch_client(args):
    config=Config(args.root)
    entry=config.root/'client/dist/main.js'
    if not entry.is_file():
        entry=Path(__file__).resolve().parents[2]/'client/dist/main.js'
    if not entry.is_file():raise AgenticError('client_missing','Build the client with npm ci && npm run build, or reinstall the deployment')
    node=config.root/'runtime/node'/('node.exe' if os.name=='nt' else 'bin/node')
    if not node.is_file():
        # Source development may use the developer's Node; installed deployments pin a runtime.
        if (Path(__file__).resolve().parents[2]/'client/src').is_dir():
            found=shutil.which('node')
            if found:node=Path(found)
        if not node.is_file():raise AgenticError('node_missing','Install the bundled Node runtime')
    command=[str(node),str(entry),'--root',str(config.root),'--python',sys.executable]
    if args.command=='ask':
        command+=['--once',args.text,'--mode','task' if args.plan_only else args.mode]
        if args.plan_only:command.append('--plan-only')
    if getattr(args,'plain',False):command.append('--plain')
    if args.json:command.append('--json')
    return subprocess.run(command).returncode


def main():
    cli = parser()
    args = cli.parse_args()
    try:
        if args.command in {'chat','ask'}:
            raise SystemExit(launch_client(args))
        result = asyncio.run(execute(args))
        print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else reply(result,root=args.root))
        if isinstance(result, dict) and result.get("ok") is False:
            raise SystemExit(1)
    except (AgenticError, OSError, ValueError) as error:
        detail = error.to_dict() if isinstance(error,AgenticError) else {'code':'client_error','message':str(error)}
        text = json.dumps({'ok':False,'error':detail},ensure_ascii=False) if args.json else error_reply(detail)
        cli.exit(1, text + '\n')
    except KeyboardInterrupt:
        cli.exit(130, "Interrupted\n")


if __name__ == "__main__":
    main()

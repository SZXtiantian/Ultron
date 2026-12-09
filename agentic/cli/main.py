"""User CLI: interactive client, one-shot requests and grouped administration."""
import argparse,asyncio,json,keyword,os,re,shutil,subprocess,sys
from pathlib import Path
from agentic.config import Config,initialize
from agentic.execution.runtime import connect,task
from agentic.execution.sessions import Sessions,stop_session
from agentic.sdk.errors import AgenticError
from agentic.protocol.transport import Transport
from agentic.cli.presentation import reply,error_reply,approval_reply


def default_root():
    if os.environ.get('AGENTIC_HOME'):return Path(os.environ['AGENTIC_HOME'])
    environment=Path(sys.prefix)
    if environment.name=='.venv' and (environment.parent/'config/agentic.toml').is_file():return environment.parent
    return Path('.runtime')


def common(parser,*,root=False):
    parser.add_argument('--root',type=Path,default=default_root() if root else argparse.SUPPRESS,help='Deployment directory')
    parser.add_argument('--json',action='store_true',default=False if root else argparse.SUPPRESS,help='Structured JSON output')
    return parser


def parser():
    cli=common(argparse.ArgumentParser(prog='agentic',description='Robot agent client and scheduling kernel'),root=True)
    cli.add_argument('--session',default=None,help='Session name or ID (default: default)')
    cli.add_argument('--mode',choices=('chat','task'),default=None,help='Initial interactive mode')
    cli.add_argument('--plain',action='store_true',help='Use line input instead of the TUI')
    cli.set_defaults(command='chat')
    commands=cli.add_subparsers(dest='command');cli.set_defaults(command='chat')
    def top(name,help):return common(commands.add_parser(name,help=help))
    def client_options(command):
        command.add_argument('--session',default=argparse.SUPPRESS,help='Existing session name or ID')
        command.add_argument('--mode',choices=('chat','task'),default=argparse.SUPPRESS)
        command.add_argument('--plain',action='store_true',default=argparse.SUPPRESS)
    client_options(top('chat','Open the interactive client (default)'))
    ask=top('ask','Send one message; default mode is chat');ask.add_argument('text');client_options(ask)
    plan=top('plan','Generate and validate a task script without executing it');plan.add_argument('text');plan.add_argument('--session',default=argparse.SUPPRESS)
    top('status','Show Kernel health')
    top('init','Initialize a deployment root')
    def group(name,help,entries):
        parent=top(name,help);actions=parent.add_subparsers(dest='action',required=True)
        return {action:common(actions.add_parser(action,help=description)) for action,description in entries}
    group('kernel','Kernel lifecycle',[('start','Start Kernel'),('stop','Stop an idle Kernel')])
    sessions=group('session','Manage saved conversations',[('list','List sessions'),('new','Create a session'),('delete','Stop and delete a session'),('stop','Stop tasks in a session')])
    sessions['new'].add_argument('name',nargs='?',default=None)
    for name in ('delete','stop'):sessions[name].add_argument('selector',help='Existing name, full ID or unique ID prefix')
    tasks=group('task','Inspect or stop ACB tasks',[('list','List known tasks'),('show','Show task details'),('stop','Cancel a task')])
    tasks['list'].add_argument('--session',default=argparse.SUPPRESS)
    for name in ('show','stop'):tasks[name].add_argument('id',help='Full ACB ID or unique prefix')
    resources=group('resource','Inspect resource leases and isolation',[('list','Show resources'),('reset','Clear isolation after operator verification')])
    resources['reset'].add_argument('name');resources['reset'].add_argument('--verified-stopped',action='store_true')
    sdk=group('sdk','SDK catalog and direct calls',[('list','Describe available capabilities'),('call','Call an SDK capability without LLM planning')])
    sdk['call'].add_argument('name');sdk['call'].add_argument('--args',default='{}');sdk['call'].add_argument('--plan-only',action='store_true')
    apps=group('app','Executable Apps and configuration',[('list','List installed Apps'),('run','Run an App without LLM planning'),('config','Show effective App settings')])
    apps['run'].add_argument('name');apps['run'].add_argument('--args',default='{}');apps['run'].add_argument('--plan-only',action='store_true')
    apps['config'].add_argument('name')
    run=top('run','Validate and execute a local policy file');run.add_argument('file',type=Path);run.add_argument('--plan-only',action='store_true')
    return cli


async def resolve_task(admin,selector):
    if re.fullmatch('[0-9a-f]{32}',selector):
        await admin.request('task_status',acb_id=selector);return selector
    if not re.fullmatch('[0-9a-f]{1,31}',selector):raise AgenticError('arguments','Enter an ACB ID or unique prefix')
    rows=await admin.request('tasks');matches=[r['id'] for r in rows if r['id'].startswith(selector)]
    if len(matches)!=1:raise AgenticError('task_not_found' if not matches else 'task_ambiguous','Task ID is missing or ambiguous; use the full ID')
    return matches[0]


async def execute(args):
    if args.command=='init':return {'root':str(initialize(args.root))}
    config=Config(args.root)
    async def approve(operation):
        print('\n'+approval_reply(operation['approval']))
        try:return (await asyncio.to_thread(input,'YES 批准本次动作，其他输入拒绝：')).strip()=='YES'
        except EOFError:return False
    if args.command=='session':
        store=Sessions(config.root)
        if args.action=='list':return {'kind':'session_list','sessions':store.list()}
        if args.action=='new':return {'kind':'session_created',**store.create(args.name)}
        return await stop_session(config,store,args.selector,delete=args.action=='delete')
    if args.command=='app':
        from agentic.execution.apps import Apps
        apps=Apps(config.root,None)
        if args.action=='list':return {'kind':'app_list','apps':apps.catalog()}
        if args.action=='config':return apps.configuration(args.name)
    if args.command=='status' or args.command=='kernel':
        admin=Transport(await connect(config,start=args.command=='kernel' and args.action=='start'))
        return await admin.request('shutdown' if args.command=='kernel' and args.action=='stop' else 'health')
    if args.command in ('task','resource','sdk'):
        admin=Transport(await connect(config,start=True))
        if args.command=='task':
            if args.action=='list':
                owner=Sessions(config.root).resolve(args.session)['id'] if args.session else None
                return {'kind':'task_list','tasks':await admin.request('tasks',conversation_id=owner)}
            key=await resolve_task(admin,args.id)
            return await admin.request('task_status' if args.action=='show' else 'cancel_task',**({'acb_id':key}))
        if args.command=='resource':
            if args.action=='list':return await admin.request('resources')
            return await admin.request('reset_resource',name=args.name,acknowledgement='VERIFIED_STOPPED' if args.verified_stopped else '')
        if args.action=='list':return await admin.request('catalog')
    owner=Sessions(config.root).resolve(args.session or 'default')['id']
    if args.command=='run':source=args.file.read_text(encoding='utf-8-sig')
    elif args.command in ('sdk','app'):
        params=json.loads(args.args)
        if not isinstance(params,dict):raise AgenticError('arguments','--args must be a JSON object')
        json.dumps(params,allow_nan=False)
        if args.command=='sdk':
            from agentic.sdk.contracts import CONTRACTS
            contract=CONTRACTS.get(args.name)
            if not contract:raise AgenticError('unknown_capability','Unknown SDK method: '+args.name)
            params=contract.inputs(params)
            source='async def main(sdk, apps):\n    return await '+contract.sdk_method+'('+', '.join(k+'='+repr(v) for k,v in params.items())+')\n'
        else:
            if any(not k.isidentifier() or keyword.iskeyword(k) or k.startswith('_') for k in params):raise AgenticError('arguments','Invalid App parameter name')
            source='async def main(sdk, apps):\n    return await apps.run('+repr(args.name)+''.join(', '+k+'='+repr(v) for k,v in params.items())+')\n'
    else:raise AgenticError('command','Unsupported command')
    return await task(config,script=source,plan_only=args.plan_only,approve=approve,conversation_id=owner)


def launch_client(args):
    config=Config(args.root);session=Sessions(config.root).resolve(args.session or 'default')
    entry=config.root/'client/dist/main.js'
    if not entry.is_file():entry=Path(__file__).resolve().parents[2]/'client/dist/main.js'
    if not entry.is_file():raise AgenticError('client_missing','Build or reinstall the client')
    node=config.root/'runtime/node'/('node.exe' if os.name=='nt' else 'bin/node')
    if not node.is_file():
        found=shutil.which('node') if (Path(__file__).resolve().parents[2]/'client/src').is_dir() else None
        if not found:raise AgenticError('node_missing','Install the bundled Node runtime')
        node=Path(found)
    command=[str(node),str(entry),'--root',str(config.root),'--python',sys.executable,'--session',session['id']]
    if args.command in ('ask','plan'):
        command+=['--once',args.text,'--mode','task' if args.command=='plan' else args.mode or 'chat']
        if args.command=='plan':command.append('--plan-only')
    elif args.mode:command+=['--mode',args.mode]
    if args.plain:command.append('--plain')
    if args.json:command.append('--json')
    return subprocess.run(command).returncode


def main():
    cli=parser();args=cli.parse_args()
    try:
        if args.command in ('chat','ask','plan'):raise SystemExit(launch_client(args))
        result=asyncio.run(execute(args));print(json.dumps(result,ensure_ascii=False,indent=2) if args.json else reply(result,root=args.root))
        if isinstance(result,dict) and result.get('ok') is False:raise SystemExit(1)
    except (AgenticError,OSError,ValueError) as error:
        detail=error.to_dict() if isinstance(error,AgenticError) else {'code':'client_error','message':str(error)}
        cli.exit(1,(json.dumps({'ok':False,'error':detail},ensure_ascii=False) if args.json else error_reply(detail))+'\n')
    except KeyboardInterrupt:cli.exit(130,'Interrupted\n')
if __name__=='__main__':main()

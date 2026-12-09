"""Explicit session lifecycle. Resolving or reading never creates a session."""
import asyncio,json,re,shutil,time,uuid
from pathlib import Path
from contextlib import contextmanager
import os
from agentic.config import private_write
from agentic.sdk.errors import AgenticError

ID=re.compile(r'[A-Za-z0-9_-]{1,64}\Z')

class Sessions:
    def __init__(self,root):
        self.base=Path(root).resolve()/'var/conversations'
        if self.base.is_symlink():raise AgenticError('session_path','Session root must not be a symlink')
        self.base.mkdir(parents=True,exist_ok=True)
        with self.locked():
            default=self.base/'default'
            if default.is_symlink():raise AgenticError('session_path','Session directory must not be a symlink')
            default.mkdir(exist_ok=True)
            if not (default/'meta.json').exists():private_write(default/'meta.json',json.dumps({'id':'default','title':'默认对话','created_at':time.time()},ensure_ascii=False))
    @contextmanager
    def locked(self):
        path=self.base.parent/'run/sessions.lock';path.parent.mkdir(parents=True,exist_ok=True)
        if path.is_symlink():raise AgenticError('session_path','Session lock must not be a symlink')
        with path.open('a+b') as stream:
            if os.name=='nt':
                import msvcrt
                stream.seek(0)
                if path.stat().st_size==0:stream.write(b'0');stream.flush()
                stream.seek(0);msvcrt.locking(stream.fileno(),msvcrt.LK_LOCK,1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(),fcntl.LOCK_EX)
            try:yield
            finally:
                if os.name=='nt':stream.seek(0);msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
                else:fcntl.flock(stream.fileno(),fcntl.LOCK_UN)
    def path(self,key):
        if not isinstance(key,str) or not ID.fullmatch(key):raise AgenticError('session','Invalid session ID')
        path=self.base/key
        if path.is_symlink() or path.resolve().parent!=self.base.resolve():raise AgenticError('session_path','Invalid session path')
        for name in ('meta.json','context.json','mode.txt'):
            if (path/name).is_symlink():raise AgenticError('session_path','Session files must not be symlinks')
        if not path.is_dir() or not (path/'meta.json').is_file():raise AgenticError('session_not_found','Session does not exist; use /new or agentic session new')
        return path
    def info(self,key):
        path=self.path(key)
        try:row=json.loads((path/'meta.json').read_text(encoding='utf-8'))
        except (OSError,ValueError):raise AgenticError('session','Session metadata is unreadable') from None
        if row.get('id')!=key or not isinstance(row.get('title'),str):raise AgenticError('session','Invalid session metadata')
        return {**row,'created_at':row.get('created_at',(path/'meta.json').stat().st_mtime)}
    def list(self):
        with self.locked():return self._list()
    def _list(self):
        rows=[self.info(p.name) for p in self.base.iterdir() if p.is_dir()]
        return sorted(rows,key=lambda r:(r['id']!='default',r['created_at'],r['id']))
    def resolve(self,selector):
        if not isinstance(selector,str) or not selector.strip():raise AgenticError('session','Enter a session name or ID')
        selector=selector.strip();rows=self.list()
        exact=next((r for r in rows if r['id']==selector),None)
        if exact:return exact
        names=[r for r in rows if r['title'].casefold()==selector.casefold()]
        if len(names)==1:return names[0]
        if len(names)>1:raise AgenticError('session_ambiguous','Multiple sessions have that name; use an ID')
        prefixes=[r for r in rows if r['id'].startswith(selector)]
        if len(prefixes)==1:return prefixes[0]
        if len(prefixes)>1:raise AgenticError('session_ambiguous','Session ID prefix is not unique')
        raise AgenticError('session_not_found','No matching session; switching does not create one')
    def create(self,title=None):
        with self.locked():return self._create(title)
    def _create(self,title):
        rows=self._list();names={r['title'].casefold() for r in rows}
        title=title.strip() if isinstance(title,str) else title
        if title in (None,''):
            title='新对话';number=2
            while title.casefold() in names:title='新对话 '+str(number);number+=1
        if not isinstance(title,str) or len(title)>128 or any(ord(c)<32 for c in title):raise AgenticError('session','Session name must be at most 128 characters without control characters')
        if title.casefold() in names or title in {r['id'] for r in rows}:raise AgenticError('session_exists','Session name already exists or conflicts with an ID')
        row={'id':uuid.uuid4().hex,'title':title,'created_at':time.time()}
        private_write(self.base/row['id']/'meta.json',json.dumps(row,ensure_ascii=False))
        return row
    def remove(self,key):
        if key=='default':raise AgenticError('session_protected','default cannot be deleted; use /clear to reset its context')
        with self.locked():
            path=self.path(key);shutil.rmtree(path)

async def stop_session(config,store,selector,*,delete=False):
    from agentic.execution.runtime import connect
    from agentic.protocol.transport import Transport
    row=store.resolve(selector)
    if delete and row['id']=='default':raise AgenticError('session_protected','default cannot be deleted; use /clear')
    admin=Transport(await connect(config,start=True))
    reply=await admin.request('stop_conversation',conversation_id=row['id'])
    if not reply.get('model_cleanup_complete',True):raise AgenticError('cleanup_pending','Model cleanup is not confirmed; session retained')
    warnings=[]
    for key in reply['cancelling']:
        for _ in range(300):
            state=await admin.request('task_status',acb_id=key)
            if state['done']:
                if state['report'].get('state')=='cleanup_failed':warnings.append(key)
                break
            await asyncio.sleep(.1)
        else:raise AgenticError('cleanup_pending','Task cleanup still pending; session retained')
    if delete:store.remove(row['id'])
    return {'kind':'session_deleted' if delete else 'session_stopped','id':row['id'],'title':row['title'],'cleanup_warnings':warnings}

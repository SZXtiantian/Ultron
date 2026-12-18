import asyncio
import hashlib
import json
import os
import re
import signal
import time
from pathlib import Path
from uuid import uuid4

from ..acb.lease import require
from ...sdk.errors import AgenticError

BUILD = '9e7a0955611d0ce6ad198b8b750cbb90ee1d120b'
HERE = Path(__file__).parent
PINS = {
    'apps/cli/lib/bin.js': '9559b435616f1363a0766f87120c8b772c4a43950abf8ee40e81bbac7fa151d1',
    'python/sdk/src/deepseek_harness/api.py': 'ccd851563abf37d79dbbb954e5130ee32f169e974b9ea42699684625f1da1950',
}


def directory(path):
    path.mkdir(mode=0o700, exist_ok=True)
    if path.resolve() != path or path.stat().st_mode & 0o077:
        raise ValueError('unsafe harness directory')
    return path


class Runtime:
    def __init__(self, store, key, lease, install):
        if not re.fullmatch('[0-9a-f]{32}', key):
            raise ValueError('invalid parent')
        self.store, self.key, self.lease = store, key, lease
        self.base = Path(install).resolve()
        self.root = directory(directory(store.path.absolute().parent/'harness')/key)
        self.team = store.read(key).get("runtime_kind") == "offline-team"
        self.instance = uuid4().hex
        self.proc = None
        self.lock = asyncio.Lock()
        self.closed = False
        self.gateway = None

    def row(self):
        row = self.store.read(self.key)
        require(row, self.lease)
        if row['desired'] != 'RUNNING' or time.time() >= row['deadline']:
            raise RuntimeError('inactive parent')
        return row

    def prepare(self):
        src = self.base/'dsh'
        if any(hashlib.sha256((src/p).read_bytes()).hexdigest() != digest
               for p, digest in PINS.items()):
            raise ValueError('unexpected harness build')
        if any(p.is_symlink() for p in self.root.rglob('*')):
            raise ValueError('unsafe link')
        for d in ('home','work','tmp'):
            directory(self.root/d)
        for name in ('offline.mjs','profile.yml'):
            file = HERE/name
            if self.team:
                file = HERE/'team.yml' if name=='profile.yml' else HERE.parents[2]/'plugins/deepseek-harness/team.mjs'
            if self.gateway and not self.team:
                file = HERE/'gateway.yml' if name=='profile.yml' else HERE.parents[2]/'plugins/deepseek-harness/gateway.mjs'
            text = file.read_text().replace('@SOURCE@',str(src)).replace('@HOME@',str(self.root))
            if self.gateway or self.team:
                ipc = HERE.parents[2]/'plugins/deepseek-harness/ipc.mjs'
                (self.root/'ipc.mjs').write_text(ipc.read_text())
            (self.root/name).write_text(text)
        return src

    async def receive(self):
        line = await asyncio.wait_for(self.proc.stdout.readline(), 70 if self.gateway else 15)
        row = self.row()
        if self.closed or row['runtime_instance_id'] != self.instance:
            raise RuntimeError('fenced runtime')
        if not line:
            raise RuntimeError('harness exited')
        data = json.loads(line)
        if data['session'] != self.session:
            raise RuntimeError('session mismatch')
        return data

    async def start(self):
        row = self.row()
        src = await asyncio.to_thread(self.prepare)
        old = row.get('root_session_id')
        self.session = old or 'session-'+uuid4().hex
        if old and (row['home_ref'] != self.key or row['harness_build'] != BUILD
                    or not re.fullmatch('session-[0-9a-f]{32}',old)):
            raise ValueError('invalid session ownership')
        with self.store.edit(self.key, lease=self.lease) as (_, r):
            r.update(runtime_instance_id=self.instance, home_ref=self.key,
                     harness_build=BUILD, runtime_status='starting')
        if self.gateway:
            self.gateway.start()
        node = self.base/'tools/node_modules/node/bin'
        env = dict(ULTRON_ROOT=self.session, HOME=str(self.root), TMPDIR=str(self.root/'tmp'), OPENSSL_CONF='/dev/null',
                   PYTHONPATH=str(src/'python/sdk/src'), PATH=str(node)+':/usr/bin')
        if self.gateway:
            env['ULTRON_METERED']='1'
        with (self.root/'worker.log').open('ab') as log:
            spawn = asyncio.create_task(asyncio.create_subprocess_exec(
                '/opt/conda/bin/python', '-Bs', str(HERE/'worker.py'), str(src),
                str(node), self.session, 'resume' if old else 'new', env=env, cwd=self.root,
                start_new_session=True, stdin=-1, stdout=-1, stderr=log))
            try:
                self.proc = await asyncio.shield(spawn)
            except asyncio.CancelledError:
                self.proc = await spawn
                await self.dispose()
                raise
        self.pid = (await self.receive())['pid']

    async def run(self, message):
        async with self.lock:
            self.row()
            with self.store.edit(self.key, lease=self.lease) as (_, r):
                if not self.gateway:
                    if r.get('test_calls',0) >= r['test_limit']:
                        raise RuntimeError('test quota exhausted')
                    r['test_calls']=r.get('test_calls',0)+1
                r['runtime_status']='busy'
            # Only one request can own this root session under self.lock.
            if self.gateway:
                self.gateway.root_error=None
            self.proc.stdin.write((json.dumps(message)+'\n').encode())
            await self.proc.stdin.drain()
            reply = await self.receive()
            with self.store.edit(self.key, lease=self.lease) as (db,r):
                r.update(root_session_id=self.session, runtime_status='idle')
                code=self.gateway.root_error if self.gateway else None
                if code or 'sdk_finish' in reply:
                    code=code or 'harness_incomplete'
                    self.store.event(db,self.key,'harness.reply_error',
                                     dict(code=code,session=self.session,sdk_finish=reply.get('sdk_finish')))
                else:
                    self.store.event(db,self.key,'harness.reply',reply)
            if code:
                raise AgenticError(code,'Harness could not return a complete reply')
            return reply

    async def dispose(self):
        if self.closed:
            return
        self.closed = True
        if self.gateway:
            await self.gateway.close()
        if self.proc:
            self.proc.stdin.close()
            try:
                await asyncio.wait_for(self.proc.wait(), 2)
            except asyncio.TimeoutError:
                pass
            try:
                os.killpg(self.proc.pid,signal.SIGKILL)
            except ProcessLookupError:
                pass
            await asyncio.wait_for(self.proc.wait(), 2)


async def offline_turn(manager, key, lease):
    """Only the host may enqueue an offline test input. Never replay after a crash."""
    store = manager.store
    rt = Runtime(store, key, lease, os.environ['ULTRON_HARNESS_BUILD'])
    try:
        await rt.start()
        with store.edit(key, lease=lease) as (_, row):
            message = row.pop('test_message', None)
        if message is not None:
            if rt.team:
                from .team import delegate
                await delegate(rt, message)
            else:
                await rt.run(message)
        with store.edit(key, lease=lease) as (_, row):
            row['status'] = 'WAITING_HUMAN'
    finally:
        status = 'lost'
        try:
            await rt.dispose()
            status = 'closed'
        finally:
            with store.edit(key,lease=lease) as (_,row):
                row['runtime_status'] = status

import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from agentic.config import Config, initialize, private_write
from agentic.kernel.runtime import Kernel
from agentic.execution.harness.runtime import Runtime
from agentic.execution.harness.gateway import Gateway

BASE = os.getenv('ULTRON_HARNESS_BUILD')


@unittest.skipUnless(BASE,'needs pinned SDK')
class GatewayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=initialize(Path(tmp.name))
        self.received=received=[]
        self_owner=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers['content-length'])))
                received.append(body['messages'])
                data=dict(choices=[dict(message=dict(content=getattr(self_owner,'response',lambda msgs:'advice')(body['messages'])),finish_reason='stop')],
                          usage=dict(total_tokens=30,prompt_tokens=25,completion_tokens=5))
                if getattr(self_owner,'truncate',False):
                    data['choices'][0]['finish_reason']='length'
                    self_owner.truncate=False
                if getattr(self_owner,'finish',None):
                    data['choices'][0]['finish_reason']=self_owner.finish
                    self_owner.finish=None
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(data).encode())
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addAsyncCleanup(asyncio.to_thread,server.shutdown)
        path=root/'config/agentic.toml'
        private_write(path,path.read_text().replace('https://api.deepseek.com/v1',
            'http://127.0.0.1:'+str(server.server_port)+'/v1').replace('model = ""','model = "fake"'))
        private_write(root/'config/secrets.env','AGENTIC_LLM_API_KEY=test')
        self.k=Kernel(Config(root))
        self.addAsyncCleanup(self.k.stop)

    async def test_projection(self):
        store=self.k.acbs.store
        for mode in ('full','project','compact'):
            key=store.create(mode,'test','pick',[],{})['acb_id']
            lease=store.acquire(key,'host',600)
            with store.edit(key,lease=lease) as (_,r):
                r.update(runtime_kind='gateway',test_limit=100)
            start=len(self.received)
            sizes=[]
            state={}
            calls=0
            for i in range(50):
                if i in (0,25):
                    rt=Runtime(store,key,lease,BASE)
                    self.addAsyncCleanup(rt.dispose)
                    g=Gateway(rt,self.k,lambda row:state,mode=='full')
                    await rt.start()
                state.update(step=i,payload='held' if i<25 else 'empty',
                             evidence='frame-'+str(i),target='A' if i<25 else 'B')
                tool=dict(request=i,tool='task.read',response=dict(state),description='scene '*32)
                reply=await rt.run(json.dumps(tool))
                self.assertEqual(reply['reply'],'advice')
                messages=self.received[-1]
                dynamic=json.loads(messages[-1]['content'])
                self.assertEqual(dynamic['state'],state)
                self.assertEqual(json.loads(dynamic['history'][-1]['content'][0]['text']),tool)
                sizes.append(len(json.dumps(messages).encode()))
                if i==20 and mode=='compact':
                    self.assertIn('Compacted',(await rt.run('/compact'))['reply'])
                if i in (24,49):
                    calls+=len(g.requests)
                    await rt.dispose()
            r=store.read(key)
            self.assertEqual(len(self.received)-start,calls)
            self.assertEqual(calls,50+(mode=='compact'))
            self.assertEqual(r['spent']['model_calls'],calls)
            self.assertEqual(r['spent']['tokens'],30*calls)
            print(mode,'bytes',sizes,'sum',sum(sizes),'max',max(sizes),'calls',calls)

    async def test_shadow_reservation_does_not_lock_parent(self):
        from agentic.execution.acb.ledger import reserve
        from agentic.sdk.errors import AgenticError
        store=self.k.acbs.store
        key=store.create('shadow','test','pick',[],{})['acb_id']
        lease=store.acquire(key,'host',60)
        rt=Runtime(store,key,lease,BASE)
        rt.session='root'
        with store.edit(key,lease=lease) as (_,r):
            r.update(runtime_kind='harness',runtime_instance_id=rt.instance)
            reserve(r,'verification',500,100)
        g=Gateway(rt,self.k,lambda row:{})
        await g.infer(dict(session='root',messages=[]))
        self.assertEqual(store.read(key)['spent']['tokens'],630)
        with store.edit(key,lease=lease) as (_,r):
            r['model_reservations']['verification']['state']='unknown'
        with self.assertRaises(AgenticError) as err:
            await g.infer(dict(session='root',messages=[]))
        self.assertEqual(err.exception.code,'budget')
        self.assertEqual(len(self.received),1)

    async def test_last_call(self):
        store=self.k.acbs.store
        key=store.create('scoped','test','pick',[],dict(model_calls=1))['acb_id']
        lease=store.acquire(key,'host',60)
        rt=Runtime(store,key,lease,BASE)
        rt.session='root'
        with store.edit(key,lease=lease) as (_,r):
            r.update(runtime_instance_id=rt.instance,test_limit=5)
        from agentic.execution.harness.team import reserve
        jobs=reserve(rt,[('recovery','task','one'),('planner','task','two')])
        g=Gateway(rt,self.k,lambda row:dict(private='SECRET'))
        def request(job):
            return dict(session=job['session_id'],activation=job['activation_id'],messages=[])
        with self.assertRaises(PermissionError):
            await g.infer(dict(request(jobs[0]),session='wrong'))
        results=await asyncio.gather(*(g.infer(request(job)) for job in jobs),return_exceptions=True)
        self.assertEqual(sum(isinstance(r,dict) for r in results),1)
        self.assertNotIn('SECRET',str(self.received))
        self.assertEqual(len(self.received),1)
        self.assertEqual(store.read(key)['spent']['model_calls'],1)

    async def test_views(self):
        from agentic.execution.harness.gateway import view
        store=self.k.acbs.store
        key=store.create('scoped','test','pick',[],{})['acb_id']
        store.acquire(key,'host',60)
        row=store.read(key)
        self.assertEqual(view(self.k,row,'task.read')['current_goal'],'pick')
        for name in ('robot.move_tip','grasp.plan','placement.plan','evidence.verify',
                     'operation.read','world.read'):
            with self.assertRaises(PermissionError):
                view(self.k,row,name,operation='foreign')

    async def test_metered_spawn(self):
        from agentic.execution.harness.team import delegate
        store=self.k.acbs.store
        key=store.create('spawn','test','pick',[],{})['acb_id']
        lease=store.acquire(key,'host',60)
        with store.edit(key) as (_,r):
            r.update(runtime_kind='offline-team',test_limit=4)
        rt=Runtime(store,key,lease,BASE)
        self.addAsyncCleanup(rt.dispose)
        Gateway(rt,self.k,lambda row:{})
        await rt.start()
        result=await delegate(rt,[('planner','task','one'),('recovery','task','two')])
        self.assertEqual([x['result']['advice'] for x in result],['advice']*2)
        self.assertEqual(len(self.received),2)
        self.assertEqual(store.read(key)['spent']['model_calls'],2)

    async def test_root_incomplete_retry(self):
        from agentic.execution.harness.autonomous import Supervisor
        from agentic.sdk.errors import AgenticError
        store=self.k.acbs.store
        key=store.create('bounded','test','pick',[],{})['acb_id']
        lease=store.acquire(key,'host',60)
        with store.edit(key,lease=lease) as (_,row):
            row.update(runtime_kind='harness')
        host=Supervisor(self.k.acbs,key,lease)
        self.addAsyncCleanup(host.rt.dispose)
        await host.rt.start()
        replies=iter(['{"action":"transport"}','{"action":"hold"}','',' '])
        self.response=lambda msgs:next(replies)
        self.truncate=True
        self.assertEqual(await host.request('Return JSON'),{'action':'hold'})
        with self.assertRaises(AgenticError) as err:
            await host.request('Return JSON')
        self.assertEqual(err.exception.code,'execution_no_progress')
        self.assertEqual(store.read(key)['spent']['model_calls'],4)
        self.assertEqual(store.read(key)['spent']['tokens'],120)

        with store.connection() as db:
            rows=db.execute("SELECT kind,payload FROM events WHERE parent=? AND kind IN ('harness.reply','harness.invalid_reply','harness.reply_error') ORDER BY seq",(key,)).fetchall()
        self.assertEqual([json.loads(v)['reason'] for k,v in rows if k=='harness.invalid_reply'],
                         ['truncated','empty','empty'])
        self.assertEqual(sum(k=='harness.reply' for k,_ in rows),1)
        self.assertEqual(sum(k=='harness.reply_error' for k,_ in rows),3)
        self.assertIsNone(host.rt.proc.returncode)

    async def test_root_unexpected_finish_and_budget(self):
        from agentic.execution.harness.autonomous import Supervisor
        from agentic.sdk.errors import AgenticError
        store=self.k.acbs.store
        key=store.create('budget','test','pick',[],dict(model_calls=1))['acb_id']
        lease=store.acquire(key,'host',60)
        with store.edit(key,lease=lease) as (_,row):
            row.update(runtime_kind='harness')
        host=Supervisor(self.k.acbs,key,lease)
        self.addAsyncCleanup(host.rt.dispose)
        await host.rt.start()
        self.response=lambda msgs:'{"action":"transport"}'
        self.finish='tool_calls'
        with self.assertRaises(AgenticError) as err:
            await host.request('Return JSON')
        self.assertEqual(err.exception.code,'budget')
        self.assertEqual(len(self.received),1)
        self.assertEqual(store.read(key)['spent']['model_calls'],1)
        self.assertIsNone(host.rt.proc.returncode)

    def test_deepseek_wire_scope(self):
        from unittest.mock import patch
        from agentic.adapters.llm.completions import Completions
        client=Completions(self.k.config)
        with patch.dict(client.config.llm,model='deepseek-flash',base_url='https://api.deepseek.com'), patch(
                'agentic.adapters.llm.completions.request.build_opener') as opener:
            send=opener.return_value.open
            send.return_value.__enter__.return_value.read.return_value=b'{"choices":[{"message":{"content":"{}"},"finish_reason":"stop"}]}'
            for flag in (True,False):
                client._request([dict(role='user',content='Return JSON')],root_plan=flag,json_mode=flag,max_tokens=4096)
                body=json.loads(send.call_args.args[0].data)
                self.assertEqual(body.get('thinking'),{'type':'disabled'} if flag else None)
                self.assertEqual(body['max_tokens'],4096)

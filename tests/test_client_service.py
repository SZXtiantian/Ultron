"""Client protocol/session isolation and cancellable model transport, without external APIs."""
import asyncio,json,tempfile,unittest
from pathlib import Path
from agentic.config import Config,initialize,private_write
from agentic.kernel.runtime import Kernel
from agentic.execution.service import Service
from agentic.sdk.errors import AgenticError

class ClientServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=initialize(Path(self.temp.name));self.config=Config(self.root)
        self.kernel=Kernel(self.config);endpoint=await self.kernel.start();private_write(self.root/'var/run/kernel.json',json.dumps(endpoint))
        self.events=[];self.service=Service(self.config,self.events.append)
        for key in ('a','b'):private_write(self.root/'var/conversations'/key/'meta.json',json.dumps({'id':key,'title':key}))
    async def asyncTearDown(self):await self.kernel.stop();self.temp.cleanup()
    async def request(self,method,conversation='a',**params):return await self.service.dispatch(method,{'conversation_id':conversation,**params},'request')
    async def test_context_and_modes_are_isolated_and_legacy_context_is_preserved(self):
        private_write(self.root/'var/context/current.json',json.dumps({'summary':'original','messages':[]}))
        self.assertEqual((await self.request('context','default'))['summary'],'original')
        await self.request('context','a',value={'summary':'only a','messages':[]})
        await self.request('set_mode','a',mode='task')
        self.assertEqual((await self.request('initialize','a'))['client']['default_mode'],'task')
        self.assertEqual((await self.request('initialize','b'))['client']['default_mode'],'chat')
        self.assertEqual((await self.request('context','b'))['summary'],'')
        self.assertEqual((await self.request('context','a'))['summary'],'only a')
    async def test_superseded_draft_cannot_validate_or_submit(self):
        await self.request('set_mode',mode='task');turn=await self.request('begin_turn')
        await self.request('cancel_planning',turn_id=turn['turn_id'])
        for method in ('validate','task'):
            with self.assertRaises(AgenticError):await self.request(method,turn_id=turn['turn_id'],source='async def main(sdk, apps):\n    return await sdk.system.info()')
        self.assertFalse(self.kernel.tasks.records)
    async def test_conversation_cannot_query_or_cancel_other_tasks(self):
        row=self.kernel.tasks.submit('async def main(sdk, apps):\n    return await sdk.system.sleep(1)',conversation_id='b')
        for method in ('task_status','cancel_task'):
            with self.assertRaises(AgenticError):await self.request(method,'a',acb_id=row['id'])
        self.assertIn(self.kernel.tasks.load(row['id'])['state'],('queued','running'))
    async def test_plain_knowledge_query_does_not_recover_or_mutate_acbs(self):
        key='a'*32
        private_write(self.root/'var/tasks'/key/'acb.json',json.dumps({'id':key,'state':'running','last_motion_resources':[]}))
        # Force the metadata-only path without constructing a second Kernel.
        (self.root/'var/run/kernel.json').unlink()
        value=await self.request('knowledge')
        self.assertEqual(value['source'],'configured_backend')
        self.assertEqual(json.loads((self.root/'var/tasks'/key/'acb.json').read_text())['state'],'running')
    async def test_provider_generation_is_cancelled_and_model_resource_reclaimed(self):
        import threading
        from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
        entered=threading.Event();release=threading.Event()
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']));entered.set();release.wait(5)
                body=json.dumps({'choices':[{'message':{'content':'should be discarded'},'finish_reason':'stop'}]}).encode()
                try:self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
                except (BrokenPipeError,ConnectionResetError):pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler);server.daemon_threads=True
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        path=self.root/'config/agentic.toml';text=path.read_text().replace('https://api.deepseek.com/v1','http://127.0.0.1:'+str(server.server_port)+'/v1').replace('model = ""','model = "test"')
        private_write(path,text);private_write(self.root/'config/secrets.env','AGENTIC_LLM_API_KEY=test')
        self.config.llm.update(base_url='http://127.0.0.1:'+str(server.server_port)+'/v1',model='test')
        turn=await self.request('begin_turn')
        job=asyncio.create_task(self.request('model',turn_id=turn['turn_id'],messages=[{'role':'user','content':'local test'}],stream=False))
        try:
            await asyncio.wait_for(asyncio.to_thread(entered.wait),5)
            self.assertTrue(entered.is_set());self.assertEqual(self.kernel.scheduler.resources.held.get('llm'),1)
            await self.request('cancel_planning',turn_id=turn['turn_id'])
            with self.assertRaises(AgenticError):await job
            for _ in range(300):
                if not self.kernel.scheduler.resources.held.get('llm'):break
                await asyncio.sleep(.01)
            self.assertNotIn('llm',self.kernel.scheduler.resources.held)
            self.assertTrue(all(r['state']=='cancelled' for r in self.kernel.models.requests.values()))
        finally:release.set();await asyncio.to_thread(server.shutdown);server.server_close()

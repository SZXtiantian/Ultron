"""Exercise the verifier, model queue, owned model process and HTTP transport together."""
import asyncio
import base64
import json
from dataclasses import replace
from pathlib import Path
import tempfile
import time
import unittest
from uuid import uuid4

from agentic.config import Config, initialize, private_write
from agentic.kernel.runtime import Kernel
from agentic.sdk.errors import AgenticError


class VerificationWaitTests(unittest.IsolatedAsyncioTestCase):
    response_delay = 0.4

    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.received = asyncio.Event()
        self.release = asyncio.Event()
        self.requests = []
        self.server = await asyncio.start_server(self.respond, '127.0.0.1', 0)
        self.addAsyncCleanup(self.close_server)
        root = initialize(Path(self.temp.name))
        path = root/'config/agentic.toml'
        url = 'http://127.0.0.1:%s/v1' % self.server.sockets[0].getsockname()[1]
        config = path.read_text().replace('https://api.deepseek.com/v1',url).replace('model = ""','model = "test"')
        private_write(path,config.replace('timeout = 60\n','timeout = 0.1\n'))
        private_write(root/'config/secrets.env','AGENTIC_LLM_API_KEY=test')
        self.kernel = Kernel(Config(root))
        await self.kernel.start()
        self.addAsyncCleanup(self.kernel.stop)
        store = self.kernel.acbs.store
        key = store.create(uuid4().hex,uuid4().hex,'Verify an observation',[],{})['acb_id']
        store.acquire(key,'verifier-test',180)
        self.row = store.read(key)
        self.agent = self.kernel.acbs.agent
        self.owner = self.agent.owner(self.row,call='verify-test')
        frame = uuid4().hex
        folder = root/'var/data/photos'/frame
        folder.mkdir(parents=True)
        image = folder/'frame.jpg'
        image.write_bytes(base64.b64decode(
            '/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////'
            '2wBDAf//////////////////////////////////////////////////////////////////////////////////////'
            'wAARCAABAAEDASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAX/xAAUEAEAAAAAAAAAAAAAAAAAAAAA'
            '/8QAFAEBAAAAAAAAAAAAAAAAAAAAAP/EABQRAQAAAAAAAAAAAAAAAAAAAAD/2gAMAwEAAhEDEQA/AIgA/9k='))
        stamp = time.time()
        metadata = dict(simulated=True,image_available=True,artifact_id=frame,image_path=str(image),
                        metadata_path=str(folder/'metadata.json'),width=1,height=1,frame_id='camera',
                        topic='camera',acquired_at=stamp,requested_at=stamp,received_age_s=0.,encoding='jpeg')
        (folder/'metadata.json').write_text(json.dumps(metadata))
        async def camera():
            return metadata
        caps = self.kernel.catalog.capabilities
        caps['robot.snapshot'] = replace(caps['robot.snapshot'],handler=camera)
        await self.agent.call(self.row,self.owner,'robot.snapshot',{})
        self.params = dict(artifact_id=frame,predicate='Is the observed item visible?',methods=['vlm'])
        self.scheduler = self.kernel.scheduler
        self.scheduler.timeout = 0.06
        self.scheduler.queue_timeout = 0.07

    async def respond(self,reader,writer):
        try:
            headers = (await reader.readuntil(b'\r\n\r\n')).decode().splitlines()
            length = int(next(h.split(':',1)[1] for h in headers if h.lower().startswith('content-length:')))
            self.requests.append(json.loads(await reader.readexactly(length)))
            self.received.set()
            await self.release.wait()
            content = json.dumps(dict(verdict='yes',observation='Test image received.'))
            data = json.dumps(dict(choices=[dict(message=dict(content=content),finish_reason='stop')])).encode()
            writer.write(f'HTTP/1.1 200 OK\r\nContent-Length: {len(data)}\r\nConnection: close\r\n\r\n'.encode()+data)
            await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()

    async def close_server(self):
        self.release.set()
        self.server.close()
        await self.server.wait_closed()

    def submit(self):
        return self.scheduler.submit(self.row['acb_id'],'evidence.verify',self.params,owner=self.owner)

    async def test_mismatched_model_session_cannot_read_or_spend(self):
        with self.assertRaises(AgenticError) as rejected:
            self.kernel.models.start([dict(role='user',content='question')],'another',owner=self.owner)
        self.assertEqual(rejected.exception.code,'unauthorized')
        self.assertEqual(self.requests,[])
        self.assertEqual(self.kernel.acbs.store.read(self.row['acb_id'])['spent'],self.row['spent'])

    async def test_shared_history_through_sdk_and_physical_verifier(self):
        self.release.set()
        key=self.row['acb_id']
        original=[{'role':'system','content':'private role'},{'role':'user','content':'Find the blue item.'}]
        owner=self.agent.owner(self.row,'dag_node','n1','n1')
        async def ask():
            op=self.scheduler.submit(key,'llm.chat',dict(messages=original),owner=owner,timeout=10)
            await self.agent.wait_op(key,op)
        await ask()
        parent=self.submit()
        result=await self.agent.wait_op(key,parent)
        self.assertEqual(result['status'],'PASS')
        await ask()
        self.assertEqual(len(self.requests),3)
        first,check,last=(req['messages'] for req in self.requests)
        self.assertEqual(first[0],original[0])
        self.assertEqual(last[-1],original[-1])
        history=json.loads(check[1]['content'])['acb_context']['history']
        self.assertTrue(any(i.get('question')=='Find the blue item.' for i in history))
        self.assertNotIn('private role',str(history))
        self.assertEqual([p['type'] for p in check[-1]['content']],['text','image_url'])
        last_view=json.loads(last[1]['content'])['acb_context']
        receipt=next(i for i in last_view['history'] if i['operation_id']==parent)
        self.assertEqual(receipt['capability'],'evidence.verify')
        self.assertEqual(receipt['status'],'PASS')
        self.assertIsNone(receipt['effect'])
        self.assertEqual(sum(i['role']=='assistant' for i in last_view['history']),1)
        self.assertNotIn('data:image',str(last_view))
        self.assertEqual(self.kernel.acbs.store.read(key)['spent']['model_calls'],3)

    async def test_slow_model_and_queue_preserve_verdict(self):
        first = self.submit()
        await asyncio.wait_for(self.received.wait(),10)
        second = self.submit()
        await asyncio.sleep(self.response_delay)
        self.assertEqual(len(self.requests),1)
        self.assertEqual(self.scheduler.operations[first].state,'running')
        self.release.set()
        for key in (first,second):
            result = await asyncio.wait_for(self.agent.wait_op(self.row['acb_id'],key),10)
            self.assertEqual(result['status'],'PASS')
        self.assertEqual(len(self.requests),2)
        self.assertTrue(any(part.get('type')=='image_url' for message in self.requests[0]['messages']
                            if isinstance(message['content'],list) for part in message['content']))

    async def test_cancelling_parent_drains_its_model(self):
        key = self.submit()
        await asyncio.wait_for(self.received.wait(),10)
        self.scheduler.jobs[key].cancel()
        await self.scheduler.events[key].wait()
        self.assertEqual(self.scheduler.operations[key].state,'cancelled')
        models = [o for o in self.scheduler.operations.values() if o.capability=='llm.chat']
        self.assertEqual([o.state for o in models],['cancelled'])
        self.assertNotIn('llm',self.scheduler.resources.held)

    async def test_explicit_verifier_timeout_is_honoured(self):
        key = self.scheduler.submit(self.row['acb_id'],'evidence.verify',self.params,owner=self.owner,timeout=.05)
        with self.assertRaises(AgenticError) as error:
            await self.agent.wait_op(self.row['acb_id'],key)
        self.assertEqual(error.exception.code,'timeout')

import base64
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from agentic.adapters.llm.completions import Completions
from agentic.adapters.llm.images import provider_messages
from agentic.execution.acb.adapter import KernelAdapter
from agentic.execution.acb.scene import NativeScene, photo_message
from agentic.sdk.contracts import CONTRACTS
from agentic.sdk.errors import AgenticError
from agentic.sdk.robot.types import SnapshotResult


class MultimodalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.photo = {'artifact_id':'a'*32}
        self.folder = self.root / 'var/data/photos' / self.photo['artifact_id']
        self.folder.mkdir(parents=True)
        self.jpeg = b'\xff\xd8\xff' + b'test pixels'
        image = self.folder / 'frame.jpg'
        image.write_bytes(self.jpeg)
        self.record = dict(**self.photo, image_path=str(image), image_available=True)
        self.metadata = self.folder / 'metadata.json'
        self.metadata.write_text(json.dumps(self.record))
        self.config = SimpleNamespace(root=self.root, llm={'base_url':'https://example.com','model':'test'},
                                      api_key=lambda:'test', llm_timeout=5)

    def test_camera_reference_reaches_provider_with_pixels_and_text_in_order(self):
        messages = [{'role':'system','content':'Inspect the frame.'}, photo_message('Where?', self.photo)]
        messages[1]['content'].append({'type':'text','text':'In pixels.'})
        url = {'type':'image_url','image_url':{'url':'https://example.com/image.png','detail':'low'}}
        messages[1]['content'].append(url)
        with patch('agentic.adapters.llm.completions.request.build_opener') as opener:
            response = {'choices':[{'message':{'content':'answer'}}]}
            opener.return_value.open.return_value = io.BytesIO(json.dumps(response).encode())
            self.assertEqual(Completions(self.config)._request(messages)['content'], 'answer')
            wire = json.loads(opener.return_value.open.call_args.args[0].data)['messages']
            self.assertEqual(len(opener.call_args.args), 1)
        self.assertEqual(wire[0], messages[0])
        parts = wire[1]['content']
        self.assertEqual(parts[0], messages[1]['content'][0])
        self.assertEqual(parts[1]['image_url']['url'], 'data:image/jpeg;base64,'+base64.b64encode(self.jpeg).decode())
        self.assertEqual(parts[2:], messages[1]['content'][2:])
        self.assertEqual(messages[1]['content'][1], {'type':'image_artifact', **self.photo})

    def test_explicit_direct_connection_ignores_environment_proxy(self):
        self.config.llm['use_env_proxy'] = False
        with patch('agentic.adapters.llm.completions.request.build_opener') as opener:
            body = {'choices':[{'message':{'content':'ok'}}]}
            opener.return_value.open.return_value = io.BytesIO(json.dumps(body).encode())
            Completions(self.config)._request([{'role':'user','content':'hello'}])
            self.assertEqual(opener.call_args.args[0].proxies, {})

    def test_invalid_messages_and_missing_or_escaping_photo(self):
        for message in [
            {'role':'system','content':[{'type':'image_artifact', **self.photo}]},
            photo_message('test', {'artifact_id':'../secrets'}),
            {'role':'user','content':[]},
            {'role':'user','content':[{'type':'image_url','image_url':{'url':'file:///tmp/file'}}]},
        ]:
            with self.subTest(message=message), self.assertRaises(AgenticError):
                CONTRACTS['llm.chat'].inputs({'messages':[message]})
        messages = [photo_message('test', self.photo)]
        for path in (self.root/'elsewhere.jpg', self.folder/'missing.jpg'):
            (self.root/'elsewhere.jpg').write_bytes(self.jpeg)
            self.metadata.write_text(json.dumps({**self.record, 'image_path':str(path)}))
            with self.assertRaises(AgenticError) as err:
                provider_messages(self.root, messages)
            self.assertEqual(err.exception.code, 'image_artifact')

    async def test_native_provider_receives_same_image_contract(self):
        self.config.vision = {'enabled':True,'provider':'llm'}
        kernel = SimpleNamespace(config=self.config)
        call = AsyncMock(return_value={'content':'{"landmarks":[]}', 'usage':{'total_tokens':24}})
        scene = NativeScene(kernel, self.config.vision, call)
        result = await scene.infer({'conversation_id':'test'}, self.photo, 'Locate', 'item')
        self.assertEqual(result, {'landmarks':[], 'usage_tokens':24})
        self.assertEqual(call.await_args.args[1][0]['content'][1], {'type':'image_artifact', **self.photo})
        self.assertEqual(scene.model, 'test')
        row = dict(original_goal='inspect', acceptance_criteria=[], verified_progress={},
                   planning_scene=dict(sensor_task='s', model='test', photo=self.photo, pose={}, gripper={}, landmarks=[]))
        adapter = KernelAdapter(kernel)
        with patch.object(adapter,'catalogs',return_value=([],[])), patch('agentic.execution.acb.adapter.skills',return_value=[]):
            messages = adapter.prompt(row)
        self.assertEqual(messages[-1]['content'][1], {'type':'image_artifact', **self.photo})
        self.assertEqual(json.loads(messages[-1]['content'][0]['text'])['goal'], 'inspect')

    def test_inline_image_and_multiple_artifacts(self):
        png = b'\x89PNG\r\n\x1a\n' + b'pixels'
        (self.folder/'frame.jpg').write_bytes(png)
        url = 'data:image/png;base64,' + base64.b64encode(png).decode()
        image = {'type':'image_url','image_url':{'url':url}}
        message = photo_message('Compare both frames', self.photo)
        message['content'].append(image)
        messages = CONTRACTS['llm.chat'].inputs({'messages':[message]})['messages']
        self.assertEqual(provider_messages(self.root, messages)[0]['content'][1:], [image, image])
        with patch('agentic.adapters.llm.images.MAX_ATTACHED_BYTES', len(png)), self.assertRaises(AgenticError) as err:
            provider_messages(self.root, messages)
        self.assertEqual(err.exception.code, 'image_size')

    def test_policy_can_reference_snapshot_by_attribute_or_field_name(self):
        snap = SnapshotResult(simulated=True, image_available=True, artifact_id=self.photo['artifact_id'])
        self.assertEqual(snap['artifact_id'], snap.artifact_id)
        self.assertEqual(provider_messages(self.root, [photo_message('Inspect', snap)])[0]['content'][1]['type'], 'image_url')
        with self.assertRaises(KeyError):
            snap['to_dict']

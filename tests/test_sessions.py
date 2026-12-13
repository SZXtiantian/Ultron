"""Session resolution, explicit creation, deletion fencing and CLI grammar."""
import asyncio,json,tempfile,unittest
from pathlib import Path
from agentic.config import Config,initialize,private_write
from agentic.execution.sessions import Sessions,stop_session
from agentic.execution.service import Service
from agentic.kernel.runtime import Kernel
from agentic.cli.main import parser,execute
from agentic.sdk.errors import AgenticError

class StoreTests(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.root=initialize(Path(self.temp.name));self.store=Sessions(self.root)
    def tearDown(self):self.temp.cleanup()
    def test_switch_unknown_name_or_number_never_creates(self):
        for selector in ('2','missing','不存在'):
            with self.assertRaises(AgenticError):self.store.resolve(selector)
        self.assertEqual([r['id'] for r in self.store.list()],['default'])
    def test_name_id_and_prefix_resolution(self):
        row=self.store.create('工作台 巡检')
        for selector in (row['id'],row['id'][:8],'工作台 巡检'):self.assertEqual(self.store.resolve(selector)['id'],row['id'])
    def test_duplicate_names_rejected_and_automatic_names_unique(self):
        self.store.create('Test')
        with self.assertRaises(AgenticError):self.store.create('test')
        with self.assertRaises(AgenticError):self.store.create('default')
        self.assertNotEqual(self.store.create()['title'],self.store.create()['title'])
    def test_concurrent_creators_cannot_create_duplicate_names(self):
        from concurrent.futures import ThreadPoolExecutor
        def create():
            try:return self.store.create('concurrent')['id']
            except AgenticError:return None
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:create(),range(2)))
        self.assertEqual(sum(value is not None for value in results),1)

    def test_ambiguous_prefix_and_legacy_duplicate_names_are_rejected(self):
        for key in ('a'*32,'a'*31+'b'):
            private_write(self.store.base/key/'meta.json',json.dumps({'id':key,'title':'duplicate'}))
        for selector in ('aaaa','duplicate'):
            with self.assertRaises(AgenticError):self.store.resolve(selector)
        self.assertEqual(self.store.resolve('a'*32)['id'],'a'*32)
    def test_default_protected_and_deleted_session_stays_deleted(self):
        with self.assertRaises(AgenticError):self.store.remove('default')
        row=self.store.create('remove');self.store.remove(row['id'])
        with self.assertRaises(AgenticError):self.store.path(row['id'])
        self.assertFalse((self.store.base/row['id']).exists())

class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=initialize(Path(self.temp.name));self.config=Config(self.root)
        self.kernel=Kernel(self.config);endpoint=await self.kernel.start();private_write(self.root/'var/run/kernel.json',json.dumps(endpoint))
        self.service=Service(self.config,lambda event:None)
    async def asyncTearDown(self):await self.kernel.stop();self.temp.cleanup()
    async def test_unknown_session_requests_do_not_create_even_empty_directories(self):
        for method in ('initialize','context','set_mode','events'):
            with self.assertRaises(AgenticError):await self.service.dispatch(method,{'conversation_id':'missing','value':{}},'request')
        self.assertFalse((self.root/'var/conversations/missing').exists())
    async def test_delete_cancels_task_keeps_records_and_default_and_rejects_stale_saves(self):
        store=self.service.sessions;session=store.create('work')
        default=self.root/'var/conversations/default/context.json';private_write(default,'{"summary":"keep","messages":[]}')
        before=default.read_bytes()
        row=self.kernel.tasks.submit('async def main(sdk, apps):\n    return await sdk.system.sleep(10)',conversation_id=session['id'])
        reply=await self.service.dispatch('delete_session',{'selector':session['id']},'request')
        self.assertEqual(reply['kind'],'session_deleted');self.assertEqual(self.kernel.tasks.load(row['id'])['state'],'cancelled')
        self.assertEqual(default.read_bytes(),before)
        self.assertTrue((self.root/'var/tasks'/row['id']/'result.json').exists())
        with self.assertRaises(AgenticError):await self.service.dispatch('context',{'conversation_id':session['id'],'value':{'messages':[]}},'old-client')
        self.assertFalse((store.base/session['id']).exists())
    async def test_task_listing_includes_retained_terminal_records_after_restart(self):
        key='e'*32
        private_write(self.root/'var/tasks'/key/'acb.json',json.dumps({'id':key,'state':'succeeded','created_at':1,'conversation_id':'deleted-session'}))
        self.assertTrue(any(row['id']==key for row in self.kernel.tasks.list()))
        self.assertEqual(self.kernel.tasks.list('default'),[])

    async def test_delete_default_does_not_cancel_default_tasks(self):
        row=self.kernel.tasks.submit('async def main(sdk, apps):\n    return await sdk.system.sleep(1)',conversation_id='default')
        with self.assertRaises(AgenticError):await self.service.dispatch('delete_session',{'selector':'default'},'request')
        self.assertNotIn(self.kernel.tasks.load(row['id'])['state'],('cancelling','cancelled'))

class GrammarTests(unittest.TestCase):
    def test_grouped_commands_and_global_options_at_leaf(self):
        cases=[(['sdk','call','system.info','--args','{}'],'sdk','call'),(['app','config','settings_probe'],'app','config'),
               (['session','delete','测试'],'session','delete'),(['task','show','abcd'],'task','show'),(['resource','list'],'resource','list')]
        for values,command,action in cases:
            row=parser().parse_args(values+['--json','--root','test-root'])
            self.assertEqual((row.command,row.action,row.json),(command,action,True));self.assertEqual(row.root,Path('test-root'))
        self.assertEqual(parser().parse_args([]).command,'chat')
    def test_interactive_session_and_plan_are_explicit(self):
        row=parser().parse_args(['chat','--session','工作台','--mode','task','--plain'])
        self.assertEqual((row.session,row.mode,row.plain),('工作台','task',True))
        self.assertEqual(parser().parse_args(['plan','拍照']).command,'plan')


class SpawnRaceTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_during_spawn_reaps_child_before_return(self):
        from unittest.mock import AsyncMock,patch
        from agentic.kernel.processes import spawn
        gate=asyncio.get_running_loop().create_future();process=object()
        async def create(*args,**kwargs):return await gate
        with patch('agentic.kernel.processes.asyncio.create_subprocess_exec',side_effect=create),patch('agentic.kernel.processes.terminate',new_callable=AsyncMock) as terminate:
            job=asyncio.create_task(spawn('test-child'));await asyncio.sleep(0);job.cancel();await asyncio.sleep(0)
            gate.set_result(process);await asyncio.gather(job,return_exceptions=True)
            terminate.assert_awaited_once_with(process)

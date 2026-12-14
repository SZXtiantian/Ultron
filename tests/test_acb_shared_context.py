"""Per-ACB, per-goal history. No provider or device access."""
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest

from agentic.execution.acb.context import measure, remember_operation, shared_messages
from agentic.execution.acb.store import ControlStore


class SharedHistory(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = ControlStore(Path(temp.name))
        self.key = self.create('first')
        self.messages = [{'role':'system','content':'private system role'},
                         {'role':'user','content':'current question'}]

    def create(self, request):
        key = self.store.create('same-session',request,request,[],{})['acb_id']
        self.store.acquire(key,request,120)
        return key

    def record(self, key, name='robot.move_tip', result=None, error=None, **scope):
        row = self.store.read(key)
        owner = dict(acb_id=key,session_id='same-session',attempt_id=row['attempt_id'],
                     agent_epoch=row['agent_epoch'],episode_id='scene',goal_generation=0)
        owner.update(scope)
        op = SimpleNamespace(owner=owner,task_id=key,id='op-'+str(time.time_ns()),
                             finished_at=time.time(),capability=name,kind='query',
                             state='failed' if error else 'succeeded',error=error,result=result or {})
        with self.store.transaction() as db:
            if name=='llm.chat':
                db.execute('INSERT INTO native_inputs VALUES(?,?)',
                           (op.id,json.dumps(dict(messages=self.messages))))
            remember_operation(db,self.store,op,'scene')
        return op.id

    def read(self, key=None, scene='scene', row=None, client=None):
        with self.store.connection() as db:
            row = row or self.store.read(key or self.key,db)
            return shared_messages(db,row,self.messages,scene,client or {},8192)

    def view(self, **kwargs):
        return json.loads(self.read(**kwargs)[1]['content'])['acb_context']

    def test_isolated_same_conversation_episode_goal_and_lease(self):
        other = self.create('second')
        first = self.record(self.key,result={'reason':'history A'})
        self.record(other,result={'reason':'history B'})
        self.record(self.key,attempt_id='expired')
        self.record(self.key,session_id='other')
        self.record(self.key,episode_id='old')
        self.record(self.key,goal_generation=3)
        self.assertEqual([item['operation_id'] for item in self.view()['history']],[first])
        self.assertNotIn('history A',str(self.view(key=other)))
        self.assertEqual(self.view(scene='reset')['history'],[])
        with self.store.edit(self.key) as (_,row):
            row.update(goal_generation=1,current_goal='updated')
        self.assertEqual(self.view()['history'],[])
        self.assertEqual(self.view()['goal'],'updated')

    def test_progress_is_scoped_to_receipt_goal_and_scene(self):
        op = dict(owner=dict(episode_id='scene',goal_generation=0),result=dict(effect='supported_by'))
        with self.store.edit(self.key) as (db,row):
            db.execute('INSERT INTO native_operations VALUES(?,?,?)',('check',self.key,json.dumps(op)))
            row['verified_progress']['on plate'] = dict(status='VERIFIED',operation_refs=['check'])
        self.assertEqual(self.view()['progress'],[dict(goal='on plate',status='VERIFIED',
                                                      effect='supported_by',operation_id='check')])
        self.assertNotIn('progress',self.view(scene='next'))
        with self.store.edit(self.key) as (_,row):
            row.update(goal_generation=1)
        self.assertNotIn('progress',self.view())

    def test_commit_order_resume_and_nonrecursive_inputs(self):
        self.record(self.key,'llm.chat',{'content':'decision one'})
        freeze = self.read()
        self.messages = freeze
        self.record(self.key,'llm.chat',{'content':'decision two'})
        self.assertNotIn('decision two',str(freeze))
        self.messages = [freeze[0],freeze[-1]]
        with self.store.edit(self.key) as (_,row):
            row.update(lease_until=0,agent_context=[],graph_revision=2)
        self.store = ControlStore(self.store.path.parent)
        self.store.acquire(self.key,'resumed',120)
        notes = self.view()['history']
        self.assertEqual([r['reply'] for r in notes],['decision one','decision two'])
        self.assertTrue(all(r['question']=='current question' for r in notes))
        self.assertNotIn('private system role',str(notes))
        self.assertNotIn('acb_context',str(notes))

    def test_truncated_or_unaccepted_model_output_never_shared(self):
        for text,finish in (('broken','length'),('','stop')):
            self.record(self.key,'llm.chat',dict(content=text,finish_reason=finish))
        self.record(self.key,'llm.chat',dict(content='discarded'),source='verification_shadow')
        self.assertEqual(self.view()['history'],[])

    def test_planning_decision_uses_native_parser_without_copying_policy(self):
        planner = dict(source='agent',agent_turn_id=1,call_id='turn-1')
        for message in ('{"type":"json_object"}','{"action":"ABORT","action":"WAIT"}',
                        '```json\n{"action":"POLICY_REVISE","reason":"avoid repeat","source":"private code"}\n```'):
            self.record(self.key,'llm.chat',dict(content=message),**planner)
        notes = self.view()['history']
        self.assertEqual(len(notes),1)
        self.assertEqual(json.loads(notes[0]['decision']),dict(action='POLICY_REVISE',reason='avoid repeat'))

    def test_small_window_or_budget_does_not_reject_the_caller(self):
        row = self.store.read(self.key)
        size = measure(self.messages)
        row['budget']['tokens'] = size['reservation_input']+8192
        self.assertIs(self.read(row=row),self.messages)
        self.assertIs(self.read(client={'context_tokens':size['estimated_input']+8192}),self.messages)
        self.assertEqual(row['spent']['model_calls'],0)
        self.assertEqual(len(self.messages),2)

    def test_history_retains_failure_and_distinguishes_visual_from_payload(self):
        self.record(self.key,'evidence.verify',dict(status='PASS',effect=None,goal='visible'))
        self.record(self.key,'evidence.verify',dict(status='UNKNOWN',effect='payload_held',
                                                  grip_operation_id='grip',reason='inspection_motion_missing'))
        self.record(self.key,error=dict(code='precondition_unknown',message='payload unverified',
                                        details=dict(probe_issued=True,command_may_have_been_sent=False)))
        for i in range(25):
            self.record(self.key,'robot.snapshot',dict(artifact_id='same-frame',step=32))
        records = self.view()['history']
        self.assertEqual([(r['effect'],r['status']) for r in records if 'effect' in r],
                         [(None,'PASS'),('payload_held','UNKNOWN')])
        denied = next(r for r in records if r.get('error')=='precondition_unknown')
        self.assertTrue(denied['probe_issued'])
        self.assertFalse(denied['command_may_have_been_sent'])
        self.assertLessEqual(len(self.read()[1]['content'].encode()),4096)

    def test_shadow_sees_only_context_as_of_its_evidence(self):
        first = self.record(self.key,'llm.chat',{'content':'prior decision'})
        self.record(self.key,'evidence.verify',dict(effect='payload_held',status='FAIL'))
        self.record(self.key,error=dict(code='precondition_unknown',details={'grip_operation':'other'}))
        with self.store.connection() as db:
            cutoff = db.execute('SELECT MAX(stamp) FROM events').fetchone()[0]
        from unittest.mock import patch
        with patch('time.time',return_value=cutoff+1):
            self.record(self.key,'llm.chat',{'content':'late observation'})
        with self.store.connection() as db:
            row = self.store.read(self.key,db)
            owner = dict(source='verification_shadow',context_until=cutoff,grip_operation_id='current')
            msg = shared_messages(db,row,self.messages,'scene',{},8192,owner=owner)
        historical = json.loads(msg[1]['content'])['acb_context']['history']
        self.assertEqual([entry['operation_id'] for entry in historical],[first])
        self.assertIn('late observation',str(self.view()))

    def test_images_are_references_never_implicitly_attached(self):
        self.messages[-1]['content'] = [{'type':'text','text':'describe'},
                                        {'type':'image_artifact','artifact_id':'a'*32},
                                        {'type':'image_url','image_url':{'url':'https://private.test/secret'}}]
        self.record(self.key,'llm.chat',dict(content='seen',reasoning_content='private thought'))
        self.messages[-1]['content'] = 'current question'
        note = self.view()['history'][0]
        self.assertEqual(note['image_refs'],['a'*32])
        self.assertNotIn('private',str(note))
        self.assertTrue(all(isinstance(m['content'],str) for m in self.read()))

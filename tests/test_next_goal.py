"""Offline regression for the handoff from an empty reset to an independent goal."""
import runpy
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

from agentic.execution.acb.planning import PlanningAgent, revisit_transfer, transfer_evidence
from agentic.execution.acb.store import ControlStore
from agentic.kernel.services.physical_evidence import accepted_feedback, recovery_book, reserve_grasp
from agentic.sdk.errors import AgenticError

runner=runpy.run_path(str(Path(__file__).resolve().parents[1]/'experiments/ladder/ten-goals/b05-ten.py'))


class ResetHandoff(unittest.TestCase):
    def setUp(self):
        self.row=dict(acb_id='owner')
        self.book=b=recovery_book(self.row,'ep')
        self.w=w=NS(episode='ep',session_id='stream',error=None,_ended=False,
            robot=dict(step=35,artifact_id='post',gripper_opening=1.,tcp_position_m=[0.,0.,.2]),
            pending_plate_retreat=lambda _:None)
        self.kernel=NS(world=w,effects=NS(grip_operation=lambda *_:None),
                       scheduler=NS(resources=NS(quarantined={})))
        self.details=dict(grip_operation='grip',reason='payload_lost',command_may_have_been_sent=False)
        self.graph=NS(states={'old':'FAILED'},revision=6,evidence_wait={},
            errors={'old':dict(code='precondition_failed',details=self.details)})
        self.view=dict(name='part',center_m=[.10,.1,.01],extent_m=[.12,.02,.02],step=30)
        b.update(attempts={'old':['grip']},by_target={'old':2},initial_views={'old':self.view},
                 pose_resolution=.005,destinations={'old':'dst','other':'dst'},deferred={})
        self.f=b['failures']['grip']=dict(target='old',episode='ep',owner='owner',ref='ref',grip='grip',
            checked_frame='before',reset_frame='post',reset_revision=6,contact={'position_m':[0.,0.,0.]},
            outcome='no_legal_candidate')
        w.objects={'old':dict(visible=False,status='not_visible',session_id='stream',track_id=2),
                   'new':dict(visible=True,status='observed',session_id='stream',track_id=12,first_seen_step=32)}
        w.measurement=lambda k,frame=None:dict(self.view,instance_id=k+'-instance') if (k=='old')==(frame=='before') else None
        w.resolve_id=lambda instance:instance.removesuffix('-instance')
        w.canonical=lambda k:k

    def ready(self):
        return runner['transfer_ready'](self.kernel,'owner',self.graph,self.book)

    def rebind(self):
        self.book['active']=dict(target='old',grip='grip',stage='plan',frame='post',ref='ref')
        return runner['rebind_reset'](self.w,self.book,{'old','other'})

    def test_rejected_old_segment_retired_without_rewriting_dag(self):
        self.assertTrue(self.ready())
        self.assertEqual(self.graph.states['old'],'FAILED')
        self.details['command_may_have_been_sent']=True
        self.assertFalse(self.ready())

    def test_no_cross_reset_scope(self):
        for key in ('owner','episode','reset_frame','reset_revision','grip','outcome'):
            saved=self.f.pop(key)
            self.assertFalse(self.ready(),key)
            self.f[key]=saved

    def test_no_unknown_or_unrelated_error(self):
        self.graph.states['other']='UNKNOWN'
        self.assertFalse(self.ready())
        self.graph.states.pop('other')
        self.graph.errors['other']=dict(code='precondition_failed',details={})
        self.assertFalse(self.ready())

    def test_hardware_fences_still_apply(self):
        self.w.robot['gripper_opening']=.4
        self.assertFalse(self.ready())
        self.w.robot['gripper_opening']=1.
        self.kernel.scheduler.resources.quarantined['arm']='uncertain'
        self.assertFalse(self.ready())
        self.kernel.scheduler.resources.quarantined.clear()
        self.kernel.effects.grip_operation=lambda *_:'newgrip'
        self.assertFalse(self.ready())

    def test_track_change_transfers_limits_and_rejected_contact_only_once(self):
        self.assertEqual(self.rebind(),'new')
        b=self.book
        self.assertEqual(b['active']['target'],'new')
        self.assertEqual(b['attempts'],{'new':['grip']})
        self.assertEqual(b['by_target'],{'new':2})
        self.assertEqual(self.f['target'],'old')
        self.assertEqual(accepted_feedback(self.row,'ep')[0]['target'],'new')
        self.assertIsNone(runner['rebind_reset'](self.w,b,set()))
        b['active']=None
        for oid in ('old','new'):
            with self.assertRaises(AgenticError):
                reserve_grasp(b,oid,'another',self.f['contact'],'plan')

    def test_no_ambiguous_or_conflicting_rebind(self):
        self.w.objects['other']=dict(self.w.objects['new'],track_id=13)
        self.assertIsNone(self.rebind())
        del self.w.objects['other']
        self.w.objects['old']['status']='identity_uncertain'
        self.assertIsNone(self.rebind())

    def test_conflicting_instance_or_stale_reset_keeps_original_attempt(self):
        self.w.resolve_id=lambda instance:None
        self.assertIsNone(self.rebind())
        self.w.resolve_id=lambda instance:'new'
        self.w.robot['artifact_id']='advanced'
        self.assertIsNone(self.rebind())
        self.assertEqual(self.book['attempts'],{'old':['grip']})

    def test_preexisting_and_completed_tracks_never_substituted(self):
        self.w.objects['new']['first_seen_step']=15
        self.assertIsNone(self.rebind())
        self.w.objects['new']['first_seen_step']=32
        self.book['completed']['new']={'destination':'dst'}
        self.assertIsNone(self.rebind())

    def test_slipped_item_deferred_until_scene_changes_not_marked_complete(self):
        b=self.book
        b['blocked']['old']='no_legal_candidate'
        obs={'old':self.view}
        b['deferred']['old']=transfer_evidence('old',obs,self.w.robot,'precondition_failed')
        def check():
            return revisit_transfer(b,'old',obs,dict(center_m=[.4,.1,0],extent_m=[.1,.1,.01]),self.w.robot)
        self.assertIsNone(check())
        self.w.robot['step']+=1
        obs['old']=dict(self.view,center_m=[.13,.1,.01])
        self.assertEqual(check(),'target_moved')
        self.assertFalse(b['completed'])
        b['completed']['old']={'destination':'dst'}
        self.assertIsNone(check())


class DuplicateRecovery(unittest.IsolatedAsyncioTestCase):
    async def test_stale_recovery_cannot_reopen_or_finish_a_later_attempt(self):
        with tempfile.TemporaryDirectory() as directory:
            s=ControlStore(Path(directory))
            key=s.create('s','q','resume',[],{})['acb_id']
            lease=s.acquire(key,'owner',90)
            agent=PlanningAgent(NS(store=s,kernel=NS(world=NS(episode='ep'))))
            agent._local_reset=AsyncMock(return_value='new')
            with s.edit(key) as (_,row):
                b=recovery_book(row,'ep')
                b['active']=dict(grip='g',target='old',ref='r',stage='reset',since=time.time(),visited=[])
                b['failures']['g']={'target':'old'}
            first=s.read(key)
            await agent._recover(first,lease)
            await agent._recover(first,lease)
            self.assertEqual(s.read(key)['grasp_recovery']['active']['stage'],'plan')
            with s.edit(key) as (_,row):row['grasp_recovery']['active']=None
            await agent._recover(first,lease)
            agent._local_reset.assert_awaited_once()
            self.assertIsNone(s.read(key)['grasp_recovery']['active'])

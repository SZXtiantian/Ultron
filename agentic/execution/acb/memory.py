"""Structured experience and review-only candidate records."""
from dataclasses import dataclass
import json
from typing import Literal, TypedDict
from agentic.sdk.errors import AgenticError
from agentic.sdk.schema import json_copy

Scope = Literal['TASK','ROBOT','VERTICAL','GLOBAL']

class ExperienceBundle(TypedDict):
    schema_version: int
    parent: dict
    episodes: list
    decisions: list
    evidence: dict
    memory: list

class SkillCandidate(TypedDict):
    candidate_id: str
    review_status: str
    scope: Scope
    robot: str
    task_type: str
    source_acb: str
    source_sub_acbs: list
    executions: list
    evidence: dict
    regression_results: list

@dataclass(frozen=True)
class SkillReview:
    candidate_id: str
    reviewer: str
    engineer: str
    passed: bool
    regression_results: tuple

    def __post_init__(self):
        if self.reviewer == self.engineer or not self.reviewer:
            raise ValueError('Independent reviewer required')

@dataclass(frozen=True)
class SkillPromotion:
    review: SkillReview
    scope: Scope

    def __post_init__(self):
        if not self.review.passed or not self.review.regression_results:
            raise ValueError('Passing review and regression evidence required')


class AgentMemory:
    def __init__(self, store):
        self.store=store

    def append(self,db,key,kind,record,child=None,scope='TASK'):
        if scope not in ('TASK','ROBOT','VERTICAL','GLOBAL'):
            raise AgenticError('memory','Unknown experience scope')
        if child and self.store.child(child,db)['parent_acb_id']!=key:
            raise AgenticError('memory','Episode belongs to another parent')
        data=json.dumps(json_copy(record),ensure_ascii=False)
        seq=db.execute('INSERT INTO memory(parent,child,kind,scope,record) VALUES(?,?,?,?,?)',
                       (key,child,kind,scope,data)).lastrowid
        self.store.event(db,key,'memory.'+kind,dict(memory_id=seq,sub_acb_id=child))
        return seq

    async def record_episode(self,key,episode):
        with self.store.edit(key) as (db,row):
            return self.append(db,key,'episode',episode,episode['sub_acb_id'])

    async def record_decision(self,key,decision):
        with self.store.edit(key) as (db,row):
            return self.append(db,key,'decision',decision,decision.get('sub_acb_id'))

    async def record_evidence(self,key,evidence):
        # An annotation alone never advances the parent's verified progress.
        with self.store.edit(key) as (db,row):
            return self.append(db,key,'evidence',evidence,evidence['sub_acb_id'])

    async def retrieve_experience(self,query,scope,*,acb_id=None,limit=50):
        if scope not in ('TASK','ROBOT','VERTICAL','GLOBAL') or type(limit) is not int or not 1<=limit<=200:
            raise AgenticError('memory','Invalid experience scope or limit')
        with self.store.connection() as db:
            return [dict(acb_id=parent,kind=kind,record=json.loads(record)) for parent,kind,record in db.execute(
                'SELECT parent,kind,record FROM memory WHERE scope=? AND (? IS NULL OR parent=?) AND instr(record,?)>0 ORDER BY id DESC LIMIT ?',
                (scope,acb_id,acb_id,query,limit))]

    def export_experience_bundle(self, key) -> ExperienceBundle:
        with self.store.connection() as db:
            db.execute('BEGIN')
            row = self.store.read(key,db)
            children = self.store.children(key,db)
            events = self.store.events(key,0,-1,db)['events']
            memory=[dict(kind=k,scope=s,record=json.loads(r)) for k,s,r in db.execute(
                'SELECT kind,scope,record FROM memory WHERE parent=? ORDER BY id',(key,))]
            operations=[json.loads(r[0]) for r in db.execute('SELECT body FROM native_operations WHERE acb=? ORDER BY rowid',(key,))]
            for op in operations:
                params=db.execute('SELECT body FROM native_inputs WHERE id=?',(op['id'],)).fetchone()
                if params:op['params']=json.loads(params[0])
            artifacts=[json.loads(r[0]) for r in db.execute('SELECT body FROM native_artifacts WHERE acb=?',(key,))]
            return dict(artifacts=artifacts,schema_version=2 if row.get('runtime_version')==2 else 1,parent=row,episodes=children,decisions=events,memory=memory,operations=operations,
                        evidence=row['verified_progress'])

    def propose_skill_candidate(self, key, robot) -> SkillCandidate:
        bundle = self.export_experience_bundle(key)
        if bundle['parent'].get('runtime_version')==2:
            return dict(candidate_id=key+'-candidate',review_status='PENDING',scope='TASK',robot=robot,
                        task_type=bundle['parent']['original_goal'],source_acb=key,source_sub_acbs=[],
                        executions=[dict(operation_id=o['id'],name=o['capability'],state=o['state']) for o in bundle['operations']],
                        evidence=bundle['evidence'],regression_results=[])
        return dict(candidate_id=key+'-candidate',review_status='PENDING',scope='TASK',robot=robot,
                    task_type=bundle['parent']['original_goal'],source_acb=key,
                    source_sub_acbs=[c['sub_acb_id'] for c in bundle['episodes']],
                    executions=[dict(sub_acb_id=c['sub_acb_id'],outcome=c['outcome'],
                                     receipts=(c['report'] or {}).get('receipts',[]),
                                     failure=(c['report'] or {}).get('error')) for c in bundle['episodes']],
                    evidence=bundle['evidence'],regression_results=[])

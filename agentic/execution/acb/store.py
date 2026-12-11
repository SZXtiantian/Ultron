"""Single-host durable checkpoints, fenced edits and an append-only event ledger."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

from agentic.sdk.errors import AgenticError
from .contracts import LIMITS
from . import events as ledger_events, lease as leases


def dump(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)


def uid():
    return uuid4().hex


class ControlStore:
    def __init__(self, directory):
        directory = Path(directory)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = directory / 'control.sqlite3'
        if directory.is_symlink() or self.path.is_symlink():
            raise AgenticError('invalid_root', 'ACB state directory must be private')
        if os.name != 'nt':
            directory.chmod(0o700)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        if os.name != 'nt':
            self.path.chmod(0o600)
        with self.connection() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('BEGIN IMMEDIATE')
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version == 0:
                for ddl in (
                    'CREATE TABLE parents(id TEXT PRIMARY KEY,conversation TEXT NOT NULL,request TEXT NOT NULL,fingerprint TEXT NOT NULL,revision INTEGER NOT NULL,body TEXT NOT NULL, UNIQUE(conversation,request))',
                    'CREATE TABLE children(id TEXT PRIMARY KEY,parent TEXT NOT NULL REFERENCES parents(id),rev INTEGER NOT NULL,body TEXT NOT NULL, UNIQUE(parent,rev))',
                    'CREATE TABLE events(seq INTEGER PRIMARY KEY AUTOINCREMENT,parent TEXT NOT NULL REFERENCES parents(id),kind TEXT NOT NULL,stamp REAL NOT NULL,payload TEXT NOT NULL)',
                    'CREATE INDEX by_parent ON events(parent,seq)',
                ):
                    db.execute(ddl)
                db.execute('PRAGMA user_version=1')
                version = 1
            if version == 1:
                db.execute('CREATE TABLE memory(id INTEGER PRIMARY KEY,parent TEXT NOT NULL REFERENCES parents(id),child TEXT REFERENCES children(id),kind TEXT NOT NULL,scope TEXT NOT NULL,record TEXT NOT NULL)')
                db.execute('CREATE INDEX memory_scope ON memory(scope,parent,id)')
                db.execute('PRAGMA user_version=2')
            elif version != 2:
                raise AgenticError('acb_schema', 'Unsupported ACB schema version')
            db.execute('CREATE TABLE IF NOT EXISTS native_operations(id TEXT PRIMARY KEY,acb TEXT NOT NULL,body TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS native_inputs(id TEXT PRIMARY KEY,body TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS native_artifacts(id TEXT NOT NULL,operation TEXT PRIMARY KEY,acb TEXT NOT NULL,body TEXT NOT NULL)')
            db.execute('CREATE INDEX IF NOT EXISTS native_operations_acb ON native_operations(acb)')
            db.commit()

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, isolation_level=None, timeout=10)
        try:
            db.execute('PRAGMA foreign_keys=ON')
            yield db
        finally:
            db.close()

    @contextmanager
    def transaction(self):
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()

    def create(self, conversation, request, goal, criteria, budget, replace=None, sdk_checks=None):
        requested_budget = dict(budget)
        budget = {**LIMITS, **requested_budget}
        identity=[goal,criteria,budget]+([replace] if replace else [])
        if sdk_checks is not None:
            if len(sdk_checks)!=len(criteria) or len(set(criteria))!=len(criteria):
                raise AgenticError('arguments','Provide one SDK check group for each distinct acceptance criterion')
            identity.append({'sdk_checks':sdk_checks})
        signature = hashlib.sha256(dump(identity).encode()).hexdigest()
        with self.transaction() as db:
            old = db.execute('SELECT fingerprint,body FROM parents WHERE conversation=? AND request=?',
                             (conversation,request)).fetchone()
            if old:
                stored=json.loads(old[1])
                previous_identity=[goal,criteria,{**stored['budget'],**requested_budget},*identity[3:]]
                if old[0] != signature and old[0]!=hashlib.sha256(dump(previous_identity).encode()).hexdigest():
                    raise AgenticError('duplicate', 'Request key already used for a different goal or budget')
                return json.loads(old[1])
            key, now = uid(), time.time()
            kernel_replace=replace
            if replace and db.execute('SELECT 1 FROM parents WHERE id=?',(replace,)).fetchone():
                previous=self.read(replace,db)
                if previous['conversation_id']!=conversation or previous['status']!='QUEUED' or previous['spent']['model_calls']:
                    raise AgenticError('already_started','Only a queued parent in this conversation may be replaced')
                previous.update(status='CANCELLED',desired='CANCELLED',updated_at=now,revision=previous['revision']+1)
                db.execute('UPDATE parents SET revision=?,body=? WHERE id=?',(previous['revision'],dump(previous),replace))
                self.event(db,replace,'acb.cancelled',dict(replaced_by=key))
                kernel_replace=None
            row = dict(acb_id=key, conversation_id=conversation, request_id=request, original_goal=goal,
                       current_goal=goal, goal_constraints=[], agent_context=[], agent_turn=0, graph_revision=0,
                       policy_revision=0, execution_state=None, operation_refs=[], evidence_refs=[], memory_refs=[],
                       runtime_version=2, acceptance_criteria=criteria, agent_id=uid(), agent_epoch=0, owner=None, attempt_id=None,
                       lease_until=0, heartbeat_at=None, memory_ref=key, status='QUEUED', agent_phase='INITIALIZING', desired='RUNNING',
                       current_policy_revision=0, current_execution_id=None, verified_progress={},
                       revision=1, budget=budget, spent={k:0 for k in budget if k!='seconds'},
                       created_at=now, updated_at=now, deadline=now+budget['seconds'],replace_kernel_task=kernel_replace)
            if sdk_checks is not None:
                row['sdk_checks']=sdk_checks
            db.execute('INSERT INTO parents VALUES(?,?,?,?,?,?)',(key,conversation,request,signature,1,dump(row)))
            self.event(db, key, 'acb.created', {})
            return row

    def read(self, key, db=None):
        if db is None:
            with self.connection() as conn:
                return self.read(key, conn)
        record = db.execute('SELECT body FROM parents WHERE id=?',(key,)).fetchone()
        if not record:
            raise AgenticError('not_found', 'Parent ACB not found')
        return json.loads(record[0])

    def list(self, conversation=None):
        with self.connection() as db:
            rows = db.execute('SELECT body FROM parents WHERE (? IS NULL OR conversation=?) ORDER BY rowid',
                              (conversation, conversation))
            return [json.loads(row[0]) for row in rows]

    @contextmanager
    def edit(self, key, *, lease=None, revision=None):
        with self.transaction() as db:
            row = self.read(key, db)
            old = row['revision']
            if revision is not None and old != revision:
                raise AgenticError('conflict', 'Stale ACB revision')
            if lease is not None:
                leases.require(row,lease)
            yield db, row
            row.update(revision=old+1, updated_at=time.time())
            changed = db.execute('UPDATE parents SET revision=?,body=? WHERE id=? AND revision=?',
                                 (old+1,dump(row),key,old)).rowcount
            if changed != 1:
                raise AgenticError('conflict','Concurrent ACB edit')

    def acquire(self, key, owner, ttl):
        with self.edit(key) as (db,row):
            token=leases.acquire(row,owner,ttl)
            self.event(db,key,'agent.initialized', {k:row[k] for k in ('owner','attempt_id','agent_epoch')})
            return token

    def event(self, db, key, kind, payload):
        ledger_events.append(db,key,kind,payload)

    def events(self, key, cursor=0, limit=100, db=None):
        if db is None:
            with self.connection() as conn:
                return self.events(key,cursor,limit,conn)
        return ledger_events.page(db,key,cursor,limit)

    def child(self, key, db=None):
        if db is None:
            with self.connection() as conn:
                return self.child(key,conn)
        row = db.execute('SELECT body FROM children WHERE id=?',(key,)).fetchone()
        if not row:
            raise AgenticError('not_found','Sub-ACB not found')
        return json.loads(row[0])

    def children(self, key, db=None):
        if db is None:
            with self.connection() as conn:
                return self.children(key,conn)
        return [json.loads(r[0]) for r in db.execute('SELECT body FROM children WHERE parent=? ORDER BY rev',(key,))]

    def save_child(self, db, child):
        db.execute('UPDATE children SET body=? WHERE id=? AND parent=?',
                   (dump(child),child['sub_acb_id'],child['parent_acb_id']))

    def add_child(self, db, row, source, artifact, recovery):
        key, rev = uid(), row['current_policy_revision']+1
        child = dict(sub_acb_id=key,parent_acb_id=row['acb_id'],policy_revision=rev,
                     generated_by=row['attempt_id'],execution_attempt=row['attempt_id'],agent_epoch=row['agent_epoch'],kernel_task_id=None,
                     source=source,artifact=artifact,status='QUEUED',outcome='UNKNOWN',checkpoint='prepared',
                     created_at=time.time(),report=None,planning_inputs=row.get('planning_inputs',{}))
        db.execute('INSERT INTO children VALUES(?,?,?,?)',(key,row['acb_id'],rev,dump(child)))
        row.update(current_policy_revision=rev,current_execution_id=key,agent_phase='EXECUTING')
        for kind in (['policy.replanned'] if recovery else [])+['policy.generated','policy.compiled','sub_acb.created']:
            self.event(db,row['acb_id'],kind,dict(sub_acb_id=key,policy_revision=rev))
        return child

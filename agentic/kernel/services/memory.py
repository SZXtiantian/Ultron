"""Explicit, bounded, scoped factual memory. Not chat history or Kernel state."""
from contextlib import closing
import os
import re
import sqlite3
import time
from agentic.kernel.catalog import builtin
from agentic.kernel.requests import ResourceClaim
from agentic.kernel.identity import identity
from agentic.sdk.errors import AgenticError

class MemoryService:
    def __init__(self, root):
        self.path = root / 'var/data/memory.sqlite3'
        if self.path.is_symlink(): raise AgenticError('config', 'Memory database cannot be a symlink')
        self.path.parent.mkdir(parents=True, exist_ok=True)
    def connect(self):
        if self.path.is_symlink():raise AgenticError('config','Memory database cannot be a symlink')
        # Private file before SQLite writes any user facts.
        fd=os.open(self.path,os.O_RDWR|os.O_CREAT,0o600);os.close(fd)
        if os.name != 'nt':self.path.chmod(0o600)
        db=sqlite3.connect(self.path,timeout=1)
        db.execute('CREATE TABLE IF NOT EXISTS facts (namespace TEXT, key TEXT, value TEXT, source TEXT, updated_at REAL, PRIMARY KEY(namespace,key))')
        return db

    def namespace(self, scope):
        owner = identity.get()
        if not owner or not isinstance(owner.get('session'), str):
            raise AgenticError('unauthorized', 'Memory requires trusted request ownership')
        # One local OS user/robot per deployment. No multi-tenant identity is implied.
        return 'session:' + owner['session'] if scope == 'session' else scope

    async def remember(self, key, value, scope='session'):
        namespace = self.namespace(scope)
        now = time.time()
        with closing(self.connect()) as db, db:
            count = db.execute('SELECT COUNT(*) FROM facts WHERE namespace=?', (namespace,)).fetchone()[0]
            exists = db.execute('SELECT 1 FROM facts WHERE namespace=? AND key=?', (namespace,key)).fetchone()
            if count >= 512 and not exists: raise AgenticError('memory_full', 'Memory scope fact limit reached')
            db.execute('INSERT OR REPLACE INTO facts VALUES (?,?,?,?,?)',
                       (namespace, key, value, identity.get()['source'], now))
        return {'key':key, 'scope':scope, 'updated_at':now, 'stored':True}

    async def search(self, query, scope='session', limit=5):
        namespace = self.namespace(scope)
        # Bounded lexical ranking, including CJK bigrams; no model or embedding call
        # while holding the Memory lane/database resource. This is not semantic search.
        with closing(self.connect()) as db, db:
            rows = db.execute('SELECT key,value,source,updated_at FROM facts WHERE namespace=? '
                              'ORDER BY updated_at DESC,key LIMIT 512', (namespace,)).fetchall()
        query=query.casefold().strip()
        terms=set(re.findall(r'[a-z0-9_]{2,}',query))
        for run in re.findall(r'[\u3400-\u9fff]+',query):
            terms.update(run[i:i+2] for i in range(len(run)-1))
        def score(row):
            text=(row[0]+' '+row[1]).casefold()
            return (100 if query in text else 0)+sum(term in text for term in terms)
        rows=sorted((row for row in rows if not query or score(row)>0),key=score,reverse=True)[:limit]
        return {'scope':scope, 'entries':[dict(zip(('key','value','source','updated_at'),row)) for row in rows]}

    async def forget(self, key, scope='session'):
        with closing(self.connect()) as db, db:
            deleted = db.execute('DELETE FROM facts WHERE namespace=? AND key=?',(self.namespace(scope),key)).rowcount
        return {'key':key, 'scope':scope, 'deleted':bool(deleted)}

    def register(self, registry):
        for method in ('remember','search','forget'):
            registry.register(builtin('memory.'+method, (ResourceClaim('memory.database','shared' if method=='search' else 'exclusive'),), getattr(self,method)))

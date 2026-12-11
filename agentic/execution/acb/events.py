"""Parent-scoped keyset traversal of immutable lifecycle facts."""
import json
import time


def append(db, key, kind, payload):
    data=json.dumps(payload,sort_keys=True,ensure_ascii=False,allow_nan=False)
    db.execute('INSERT INTO events(parent,kind,stamp,payload) VALUES(?,?,?,?)',(key,kind,time.time(),data))


def page(db, key, cursor, limit):
    rows=db.execute('SELECT seq,kind,stamp,payload FROM events WHERE parent=? AND seq>? ORDER BY seq LIMIT ?',
                    (key,cursor,limit))
    events=[dict(sequence=s,acb_id=key,event=k,timestamp=t,payload=json.loads(p)) for s,k,t,p in rows]
    return dict(events=events,cursor=events[-1]['sequence'] if events else cursor)

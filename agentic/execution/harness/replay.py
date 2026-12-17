"""Read only offline archive inspection. Never passes future observations to a model."""
from pathlib import Path
import json
import sqlite3
import sys

STEPS={26:[598],35:[241,244,249,254,260,267],36:[180],37:[288],38:[255],39:[220],40:[123]}


def history(folder):
    db=sqlite3.connect('file:'+str(folder/'runtime/var/data/acb/control.sqlite3')+'?mode=ro',uri=True)
    try:
        operations=[dict(json.loads(b),params=json.loads(p or '{}')) for b,p in db.execute(
            'select o.body,i.body from native_operations o left join native_inputs i on i.id=o.id order by o.rowid')]
        return operations
    finally:
        db.close()


def frame(folder,step):
    db=sqlite3.connect('file:'+str(folder/'runtime/var/data/acb/control.sqlite3')+'?mode=ro',uri=True)
    try:
        return [(entity,json.loads(body)) for entity,body in db.execute(
            'select entity,state_after from world_history where control_step=? order by rowid',(step,)) if body]
    finally:
        db.close()


def inspect(root):
    import numpy as np
    for trial in range(21,41):
        folder=(root/f'remaining-goals-v{trial}/latest').resolve()
        ops=history(folder)
        out=dict(trial=trial,archive=str(folder),trace=(folder/'trace.json').is_file(),
                 count=len(ops),last=ops[-1]['capability'],frames=[])
        for step in STEPS.get(trial,[]):
            events=frame(folder,step)
            robot=next(v for k,v in reversed(events) if k=='robot')
            photo=folder/'runtime/var/data/photos'/robot['artifact_id']
            with np.load(photo/'rgbd.npz') as f:
                valid=int((np.isfinite(f['depth_m']) & (f['depth_m']>0)).sum())
            rel=next((v for k,v in reversed(events) if k=='relation' and v.get('predicate')=='held_by'),{})
            out['frames'].append(dict(step=step,device_op=robot['operation_id'],tcp=robot['tcp_position_m'],
                depth=valid,clouds=len(list(photo.glob('instance-*/points.npy'))),
                grip=rel.get('grip_operation_id'),hold=rel.get('status'),monitor=rel.get('monitor_status')))
        yield out


if __name__=='__main__':
    for record in inspect(Path(sys.argv[1])):
        print(json.dumps(record),flush=True)

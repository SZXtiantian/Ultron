"""Fit a regularized residual scorer to video-labelled, actually executed contacts."""
import json
from pathlib import Path
import sys
import numpy as np
from scipy.optimize import minimize
from scipy.special import expit
from scipy.spatial.transform import Rotation
from grasp_feedback import FEATURES,features
from ladder_kinematics import CANONICAL_TO_WIDOWX,WidowXModel
from graspgenx_hand import URDF_FROM_MODEL,WidowXHand


def train(cases,lab,out,urdf):
    labels=json.loads((lab/'grasp-review-labels.json').read_text())
    metrics=json.loads((lab/'archive/operation-metrics.json').read_text())
    span=WidowXHand(urdf).descriptor['extents_open'][0]
    records=[]
    for run in metrics:
        group,case=run['group'],run['case']
        if group not in labels or case.split('-')[-1] not in ('13','19','21'):continue
        folder=cases/group/case
        tracefile=next((folder/'runs/evaluations').glob('*/trace.json'))
        ops=json.loads(tracefile.read_text())['operations']
        idx={o['id']:o for o in ops}
        truth=sorted((r for r in labels[group] if r['case']==case),key=lambda r:r['step'])
        commands=run['grasp_commands']
        if len(truth)!=len(commands):raise ValueError('video / closure count mismatch')
        for truth_,cmd in zip(truth,commands):
            pair=cmd['nearest_prior_candidate']
            if truth_['status'] not in ('PASS','FAIL') or not pair or pair['distance_m']>.005:continue
            grasp=idx[pair['plan']]
            params=grasp['params']
            frame=folder/'runtime/var/data/photos'/params['before']
            instance=frame/('instance-'+params['instance_id'])
            info=json.loads((instance/'instance.json').read_text())
            if truth_['status']=='PASS' and truth_['payload']!=info['name']:continue
            grip=idx[cmd['close']]
            moves=[o for o in ops if o['capability']=='robot.move_tip' and o.get('finished_at') and o['finished_at']<=grip['started_at']]
            if not moves:continue
            motion=max(moves,key=lambda o:o['finished_at'])
            if not (motion.get('result') or {}).get('target_reached'):continue
            control=motion['params']
            if 'yaw_rad' not in control:continue
            meta=json.loads((frame/'metadata.json').read_text())['proprioception']
            ik=WidowXModel(urdf,meta)
            rotation=Rotation.from_euler('ZY',[control['yaw_rad'],control.get('pitch_rad',0.)]).as_matrix()@ik.home
            closing=(rotation@CANONICAL_TO_WIDOWX@ik.tail[:3,:3].T@URDF_FROM_MODEL)[:,0]
            x=features(np.load(instance/'points.npy'),np.asarray(cmd['measured_m']),closing,info['support_z_m'],span)
            records.append(dict(group=group,case=case,object=info['name'],close=grip['id'],motion=motion['id'],
                                before=params['before'],instance=params['instance_id'],vector=x,y=int(truth_['status']=='PASS')))
    def fit(rows):
        a=np.asarray([r['vector'] for r in rows]); y=np.array([r['y'] for r in rows])
        if len(rows)<8 or min(y.sum(),len(y)-y.sum())<3:raise ValueError('too few labelled contacts')
        m=a.mean(0);s=np.maximum(a.std(0),.12);x=(a-m)/s
        def loss(b):
            z=x@b[1:]+b[0]
            return np.sum(np.logaddexp(0,z)-y*z)+2*np.sum(b[1:]**2)
        res=minimize(loss,np.zeros(5),method='BFGS')
        return dict(features=list(FEATURES),mean=m.tolist(),scale=s.tolist(),coef=res.x[1:].tolist(),bias=res.x[0],
                    train_n=len(rows),positives=int(y.sum()))
    # Layout-level validation. No grasp label from layouts 4/8 or held-out official runs enters the fit.
    folds=[]
    for lay in ['13','19','21']:
        training=[r for r in records if not r['case'].endswith('-'+lay)]
        val=[r for r in records if r['case'].endswith('-'+lay)]
        w=fit(training); x=(np.asarray([r['vector'] for r in val])-w['mean'])/w['scale']
        z=x@w['coef']+w['bias']
        folds.append(dict(layout=lay,n=len(val),brier=float(np.mean((expit(z)-[r['y'] for r in val])**2))))
    w=fit(records)
    (out/'training-records.json').write_text(json.dumps(records,indent=2))
    (out/'train-validation.json').write_text(json.dumps(folds,indent=2))
    (out/'scorer.json').write_text(json.dumps(w,indent=2))
    print(w,folds)


if __name__=='__main__':train(*map(Path,sys.argv[1:]))

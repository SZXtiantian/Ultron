"""Dimensionless pre-contact features shared by logged trials and new proposals."""
import json
from pathlib import Path
import numpy as np

FEATURES=('axial_offset','relative_contact_height','jaw_axis_alignment','local_width_ratio')


def features(cloud,tip,closing,support,span):
    points=np.asarray(cloud)
    xy=points[:,:2]-np.median(points[:,:2],axis=0)
    _,axes=np.linalg.eigh(np.cov(xy.T))
    axis=axes[:,-1]
    axial=xy@axis
    length=max(.005,np.ptp(np.percentile(axial,[3,97])))
    tip_offset=float((tip[:2]-np.median(points[:,:2],axis=0))@axis)
    near=points[abs(axial-tip_offset)<max(.005,.10*length)]
    width=np.ptp(np.percentile(near@closing,[3,97])) if len(near)>=4 else span
    height=max(.005,np.percentile(points[:,2],95)-support)
    return np.clip([2*abs(tip_offset)/length,(tip[2]-support)/height,
                    abs(axis@closing[:2]),width/span],0.,2.).tolist()


def learned_offset(features,weights):
    if tuple(weights['features'])!=FEATURES:
        raise ValueError('candidate scorer feature version mismatch')
    x=(np.asarray(features)-weights['mean'])/weights['scale']
    return float(np.clip(x@weights['coef'],-2.,2.))


def load_weights(root):
    return json.loads((Path(root)/'scorer.json').read_text())

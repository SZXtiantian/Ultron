"""CPU worker for registered RGB-D artifacts. No model, simulator or device access."""
import json
import sys
from pathlib import Path

import cv2
import numpy as np


def unknown(reason, **measurements):
    return dict(status='UNKNOWN', reason=reason, measurements=measurements)


def load_frame(folder):
    image = cv2.imread(str(folder/'frame.jpg'))
    if image is None:
        raise ValueError('RGB artifact unavailable')
    archive = folder/'rgbd.npz'
    if not archive.is_file():
        return image, None
    with np.load(archive, allow_pickle=False) as d:
        depth, k, transform = d['depth_m'], d['intrinsics'], d['base_from_camera']
    h,w = image.shape[:2]
    dh,dw = depth.shape
    y,x = np.indices((h,w))
    u,v = x*dw/w,y*dh/h
    z = depth[np.minimum(np.rint(v).astype(int),dh-1),np.minimum(np.rint(u).astype(int),dw-1)]
    xyz = np.stack(((u-k[0,2])*z/k[0,0],(v-k[1,2])*z/k[1,1],z),axis=-1)
    xyz[z<=0] = np.nan
    return image, xyz@transform[:3,:3].T + transform[:3,3]


def segment(image, target):
    left,top,right,bottom = target['bounds']
    x,y = target['pixel']
    h,w = image.shape[:2]
    if not 0<=left<x<right<w or not 0<=top<y<bottom<h:
        raise ValueError('Invalid target region')
    mask = np.zeros((h,w),np.uint8)
    models = [np.zeros((1,65),np.float64) for _ in range(2)]
    cv2.setRNGSeed(0)
    cv2.grabCut(image,mask,(left,top,right-left+1,bottom-top+1),*models,4,cv2.GC_INIT_WITH_RECT)
    _,labels = cv2.connectedComponents((mask & 1).astype(np.uint8))
    component = (labels == labels[y,x]) if labels[y,x] else np.zeros_like(mask,dtype=bool)
    if np.count_nonzero(component)<24:
        raise ValueError('Selected pixel has no resolved foreground component')
    return component


def appearance(image):
    # Compare empirical foreground/background distributions in Lab space.
    lab = cv2.cvtColor(image,cv2.COLOR_BGR2LAB).astype(np.int32)//16
    return (lab[:,:,0]*16+lab[:,:,1])*16+lab[:,:,2]


def assess(store, params, segmenter=segment):
    before,xyz = load_frame(store/params['before'])
    region = segmenter(before,params['target'])
    x,y = params['target']['pixel']
    if xyz is None:
        return unknown('source_depth_unavailable')
    finite = np.isfinite(xyz).all(axis=2)
    if not finite[y,x] or np.count_nonzero(finite & region)<24:
        return unknown('insufficient_valid_depth')
    contact = xyz[y,x]
    if not params.get('after'):
        return dict(status='PASS',reason='contact_on_segmented_surface',position_m=contact.tolist(),
                    mask_pixels=int(region.sum()),frame_id='base')
    after,xyz2 = load_frame(store/params['after'])
    if xyz2 is None or before.shape!=after.shape:
        return unknown('paired_depth_unavailable')
    a,b = np.asarray(params['positions'],dtype=float)
    delta = b-a
    if not np.isfinite([a,b]).all():
        return unknown('pose_unavailable')
    codes=appearance(before)
    ring=cv2.dilate(region.astype(np.uint8),np.ones((11,11),np.uint8)).astype(bool) & ~region
    fg=np.bincount(codes[region],minlength=4096)/region.sum()
    bg=np.bincount(codes[ring],minlength=4096)/max(1,ring.sum())
    distinctive=(fg>0.005) & (fg>4*bg)
    selected=distinctive[codes] & region & finite
    if selected.sum()<max(24,0.20*region.sum()):
        return unknown('appearance_ambiguous')
    points=xyz[selected]
    center=np.median(points,axis=0)
    radius=float(np.quantile(np.linalg.norm(points-center,axis=1),.90))
    # Distinct source and lifted support volumes are necessary for this test.
    pixel_scale=np.nanmedian(np.linalg.norm(xyz[:,1:]-xyz[:,:-1],axis=2)[region[:,1:]])
    if not np.isfinite(pixel_scale):
        return unknown('metric_resolution_unknown')
    radius=max(radius*1.35,4*pixel_scale)
    displacement=float(np.linalg.norm(delta))
    if displacement<=0:
        return unknown('inspection_motion_missing')
    axis=delta/displacement
    axial_extent=max(4*pixel_scale,float(np.quantile(np.abs((points-center)@axis),.90)))
    if delta[2]<=2*axial_extent:
        return unknown('inspection_does_not_separate_hypotheses',radius_m=radius,lift_m=float(delta[2]))
    colored=distinctive[appearance(after)] & np.isfinite(xyz2).all(axis=2)
    baseline=distinctive[codes] & finite
    expected=center+delta
    def count(cloud,mask,point):
        offsets=cloud[mask]-point
        # Along the measured motion the two test volumes must be disjoint,
        # irrespective of the object's longer dimension across that motion.
        return int(np.count_nonzero((np.linalg.norm(offsets,axis=1)<radius)
                                    & (np.abs(offsets@axis)<.5*displacement)))
    n=max(1,count(xyz,selected,center))
    occupied=count(xyz,baseline,expected)/n
    moved=count(xyz2,colored,expected)/n
    stayed=count(xyz2,colored,center)/n
    measurements=dict(source_pixels=n,source_retained=stayed,at_lifted_pose=moved,
                      preexisting_at_lifted_pose=occupied,radius_m=radius,lift_m=float(delta[2]))
    if occupied>.12:
        return unknown('lifted_volume_preoccupied',**measurements)
    source_at_grip=np.linalg.norm(contact-a)<=radius
    if source_at_grip and .35<=moved<=2.8 and stayed<.16:
        return dict(status='PASS',reason='source_vacated_and_instance_moved_with_tip',measurements=measurements)
    if .65<=stayed<=1.65 and moved<.12:
        return dict(status='FAIL',reason='target_remains_at_source_after_inspection',measurements=measurements)
    return unknown('partial_or_conflicting_instance_track',**measurements)


if __name__=='__main__':
    cv2.setNumThreads(1)
    try:
        params=json.load(sys.stdin)
        if 'operation' in params:
            from instance_geometry import plan
            result=plan(Path(sys.argv[1]),params,load_frame,segment)
        else:
            result=assess(Path(sys.argv[1]),params)
    except (ValueError, OSError, KeyError, TypeError, cv2.error) as exc:
        result=unknown(str(exc))
    print(json.dumps(result,allow_nan=False))

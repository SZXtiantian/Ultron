"""Associate public, registered RGB-D observations of the same camera."""
import json

import cv2
import numpy as np


def predicted_center(source, carry):
    from scipy.spatial.transform import Rotation
    original=np.asarray(source['center_m'])
    if not carry or source['instance_id']!=carry.get('source_instance_id'):
        return original
    endpoints=(carry['contact'],carry['release'])
    if any(p['frame_id']!='base' for p in endpoints):return original
    try:
        a,b=(np.asarray(p['position_m'],dtype=float) for p in endpoints)
        left,right=(Rotation.from_quat(p['orientation_xyzw']) for p in endpoints)
        center=b+right.apply(left.inv().apply(original-a))
        return center if center.shape==(3,) and np.isfinite(center).all() else original
    except (TypeError,ValueError):
        return original


def project_track(store, source, current_image, current_xyz, current_stamp, load, carry=None):
    """Return a current image region only for a unique appearance/shape/continuity match."""
    folder=store/source['observation_id']
    origin=json.loads((folder/'metadata.json').read_text())
    if origin['frame_id']!=current_stamp['frame_id'] or origin['acquired_at']>current_stamp['acquired_at']:
        raise ValueError('object_track_camera_or_time_mismatch')
    previous,_=load(folder)
    region=cv2.imread(str(folder/('instance-'+source['instance_id'])/'mask.png'),0)
    if region is None or previous.shape!=current_image.shape:
        raise ValueError('missing_source_track_mask')
    inside=region>0
    ring=(cv2.dilate(region,np.ones((11,11),np.uint8))>0)&~inside
    def bins(image):
        lab=cv2.cvtColor(image,cv2.COLOR_BGR2LAB).astype(np.int32)//16
        return (lab[:,:,0]*16+lab[:,:,1])*16+lab[:,:,2]
    old=bins(previous)
    fg=np.bincount(old[inside],minlength=4096)/max(1,inside.sum())
    bg=np.bincount(old[ring],minlength=4096)/max(1,ring.sum())
    valid=(fg>.004)&(fg>3*bg)
    n=int(np.count_nonzero(valid[old]&inside))
    if n<max(16,.18*inside.sum()):raise ValueError('ambiguous_object_appearance')
    gray=cv2.cvtColor(previous,cv2.COLOR_BGR2GRAY)
    target=cv2.cvtColor(current_image,cv2.COLOR_BGR2GRAY)
    features=cv2.goodFeaturesToTrack(gray,64,.008,3,mask=region)
    tracked=np.empty((0,2))
    if features is not None:
        forward,ok,_=cv2.calcOpticalFlowPyrLK(gray,target,features,None)
        back,good,_=cv2.calcOpticalFlowPyrLK(target,gray,forward,None)
        kept=(ok.ravel()>0)&(good.ravel()>0)&(np.linalg.norm((back-features)[:,0],axis=1)<1.5)
        tracked=forward[kept,0]
    current=bins(current_image)
    mask=np.uint8(valid[current]&np.isfinite(current_xyz).all(axis=2))
    mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((3,3),np.uint8))
    count,labels,stats,_=cv2.connectedComponentsWithStats(mask)
    alternatives=[]
    expected=predicted_center(source,carry)
    old_extent=np.asarray(source['extent_m'])[:2]
    for label in range(1,count):
        x,y,w,h,size=stats[label]
        if not .22*n<=size<=3.2*n or min(w,h)<3:continue
        part=labels==label
        pts=current_xyz[part]
        pts=pts[np.isfinite(pts).all(axis=1)]
        if len(pts)<24:continue
        center=np.median(pts,axis=0)
        dist=float(np.linalg.norm(center-expected))
        shared=float(np.minimum(fg,np.bincount(current[part],minlength=4096)/size).sum())
        planar=pts[:,:2]-center[:2]
        _,_,axes=np.linalg.svd(planar,full_matrices=False)
        extent=np.diff(np.percentile(planar@axes.T,[3,97],axis=0),axis=0)[0]
        shape=np.minimum(extent,old_extent)/np.maximum(np.maximum(extent,old_extent),.001)
        votes=sum(0<=int(a)<mask.shape[1] and 0<=int(b)<mask.shape[0] and labels[int(b),int(a)]==label for a,b in tracked)
        # A distant look-alike appearing after occlusion lacks motion continuity.
        if shared<.31 or min(shape)<.28 or (dist>max(.025,.6*old_extent[0]) and votes<3):continue
        score=.5*shared+.25*float(np.mean(shape))+.15*np.exp(-dist/max(.025,old_extent[0]))+.10*min(1,votes/4)
        distance=cv2.distanceTransform(part.astype(np.uint8),cv2.DIST_L2,3)
        _,_,_,pixel=cv2.minMaxLoc(distance)
        pad=max(4,int(.18*max(w,h)))
        bounds=[max(0,int(x-pad)),max(0,int(y-pad)),min(mask.shape[1]-1,int(x+w+pad)),min(mask.shape[0]-1,int(y+h+pad))]
        alternatives.append((float(score),dict(name=source['name'],pixel=list(pixel),bounds=bounds),
                             dict(appearance_overlap=shared,shape_agreement=shape.tolist(),distance_m=dist,flow_inliers=int(votes))))
    alternatives.sort(key=lambda v:-v[0])
    if not alternatives or alternatives[0][0]<.53:raise ValueError('object_track_unresolved')
    if len(alternatives)>1 and alternatives[0][0]-alternatives[1][0]<.12:raise ValueError('ambiguous_object_track')
    region,match=alternatives[0][1:]
    if carry:
        match.update(predicted_center_m=expected.tolist(),source_operation_ids=carry['source_operation_ids'])
    return region,match

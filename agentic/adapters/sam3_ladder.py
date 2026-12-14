"""Kernel-owned image segmenter for the registered RGB-D capabilities."""
import contextlib
import json
from pathlib import Path
import sys


class VideoSegmenter:
    """One pinned Transformers model per worker, one causal session per physical scene."""
    def __init__(self,root):
        import torch, transformers, time
        from transformers import Sam3VideoModel, Sam3VideoProcessor
        if transformers.__version__!='5.14.0':
            raise RuntimeError('Unexpected SAM3 Transformers version')
        self.torch=torch
        torch.set_num_threads(2)
        start=time.monotonic()
        self.processor=Sam3VideoProcessor.from_pretrained(root/'model',local_files_only=True)
        self.model=Sam3VideoModel.from_pretrained(root/'model',local_files_only=True).to(
            device='cuda',dtype=torch.bfloat16).eval()
        self.session=None
        self.calls=self.sessions=0
        self.version=dict(python=sys.version.split()[0],torch=str(torch.__version__),cuda=torch.version.cuda,
                          transformers=transformers.__version__,device=torch.cuda.get_device_name(),
                          dtype='bfloat16',model='facebook/sam3',model_loads=1,load_s=time.monotonic()-start)

    def stream(self,store,args):
        import time,resource,uuid,cv2
        import numpy as np
        from PIL import Image
        from rgbd_evidence import load_frame
        from instance_geometry import measure,write_instance
        episode,step=args['episode_id'],args['step']
        if self.session is None or self.episode!=episode:
            if step!=0 or args.get('session_id'):
                raise ValueError('tracking_continuity_lost')
            self.session=self.processor.init_video_session(inference_device='cuda',processing_device='cpu',
                video_storage_device='cpu',dtype=self.torch.bfloat16)
            self.episode,self.session_id=episode,uuid.uuid4().hex
            self.prompts=[]
            self.sessions+=1
            self.last=-1
        # Sensor step IDs may skip coalesced frames. The session still advances exactly once
        # per submitted input. Keep the strict contiguous contract for ordinary callers.
        if (step<=self.last or args.get('previous_step',step-1)!=self.last or
                (step and args.get('session_id')!=self.session_id)):
            raise ValueError('tracking_continuity_lost')
        start=time.monotonic()
        frame=store/args['artifact_id']
        image,xyz=load_frame(frame)
        with self.torch.inference_mode():
            additions=[p for p in args['categories'] if p not in self.prompts]
            if additions:
                self.processor.add_text_prompt(inference_session=self.session,text=additions)
                self.prompts.extend(additions)
            inputs=self.processor(images=Image.fromarray(image[:,:,::-1]),device='cuda',return_tensors='pt').to('cuda')
            out=self.model(inference_session=self.session,frame=inputs.pixel_values[0].to(self.torch.bfloat16),
                           reverse=False)
            result=self.processor.postprocess_outputs(self.session,out,original_sizes=inputs.original_sizes)
            ids=result['object_ids'].tolist()
            boxes=result['boxes'].tolist()
            scores=result['scores'].tolist()
            masks=result['masks'].cpu().numpy()
        self.last=step
        self.calls+=1
        inference_s=time.monotonic()-start
        labels={int(k):p for p,keys in result['prompt_to_obj_ids'].items() for k in keys}
        tracks=[]
        for track,box,score,mask in zip(ids,boxes,scores,masks):
            mask=mask.reshape(image.shape[:2]).astype(bool)
            if not mask.any():continue
            name=labels[int(track)]
            path=frame/f'sam3-{self.session_id}-{track}.png'
            if not cv2.imwrite(str(path),mask.astype('uint8')*255):raise OSError('mask_write_failed')
            item=dict(track_id=track,category=name,bbox=box,score=score,mask_ref=f'{frame.name}/{path.name}')
            tracks.append(item)
            if xyz is None:continue
            valid=mask & np.isfinite(xyz).all(axis=2)
            if not valid.any():continue
            item['position_m']=np.median(xyz[valid],axis=0).tolist()
            # Use the existing RGB-D instance contract. No association by name.
            y,x=np.unravel_index(cv2.distanceTransform(valid.astype('uint8'),cv2.DIST_L2,5).argmax(),mask.shape)
            region=dict(name=name,pixel=[int(x),int(y)],bounds=[int(v) for v in box])
            def segment(image,target):return mask
            segment.backend='sam3_video'
            try:
                info=measure(store,dict(before=frame.name,target=region),image,xyz,segment)
                info['object_id']=uuid.uuid5(uuid.UUID(self.session_id),str(track)).hex
                info['quality']['identity']='sam3_video_track'
                item['instance']=write_instance(store,info)
                item['position_m']=info['center_m']
            except (ValueError,IndexError,cv2.error) as exc:
                item['geometry_error']=str(exc)
        return dict(status='PASS',step=step,episode_id=episode,session_id=self.session_id,
                    sessions=self.sessions,calls=self.calls,added_prompts=additions,tracks=tracks,
                    inference_s=inference_s,elapsed_s=time.monotonic()-start,
                    peak_gpu_bytes=self.torch.cuda.max_memory_allocated(),
                    gpu_bytes=self.torch.cuda.memory_allocated(),
                    peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,**self.version)


class Segmenter:
    backend='sam3'

    def __init__(self,root):
        sys.path[:0]=[str(root/'source'),str(root/'deps')]
        import torch
        from sam3.model_builder import build_sam3_image_model
        from sam3.model.sam3_image_processor import Sam3Processor
        self.torch=torch
        torch.set_num_threads(2)
        model=build_sam3_image_model(load_from_HF=False,
                                     bpe_path=str(root/'source/sam3/assets/bpe_simple_vocab_16e6.txt.gz'),
                                     device='cuda',enable_inst_interactivity=False)
        # Load only the image detector. The mmap keeps video tensors out of the
        # resident CPU heap and the GPU model receives each parameter in place.
        weights=torch.load(root/'sam3.pt',map_location='cpu',weights_only=True,mmap=True)
        weights=weights.get('model',weights)
        detector={k.removeprefix('detector.'):v for k,v in weights.items() if k.startswith('detector.')}
        missing,_=model.load_state_dict(detector,strict=False)
        if missing:raise ValueError('sam3_image_checkpoint_incomplete')
        self.processor=Sam3Processor(model,device='cuda')
        self.calls=0

    def __call__(self,image,target):
        import cv2
        import numpy as np
        from PIL import Image
        x,y=target['pixel']
        left,top,right,bottom=target['bounds']
        if not (0<=left<x<right<image.shape[1] and 0<=top<y<bottom<image.shape[0]):
            raise ValueError('invalid_target_region')
        with self.torch.inference_mode(),self.torch.autocast('cuda',dtype=self.torch.bfloat16):
            self.calls+=1
            state=self.processor.set_image(Image.fromarray(cv2.cvtColor(image,cv2.COLOR_BGR2RGB)))
            output=self.processor.set_text_prompt(prompt=target['name'],state=state)
            masks=output['masks'].detach().cpu().numpy().reshape((-1,*image.shape[:2]))
        matches=[]
        for mask in masks:
            if not mask[y,x]:continue
            inside=mask[top:bottom+1,left:right+1].sum()
            if inside>=.5*mask.sum() and inside>=24:matches.append(mask)
        if not matches:raise ValueError('sam3_no_semantic_mask_at_requested_region')
        if len(matches)>1:raise ValueError('sam3_ambiguous_masks_at_seed')
        return matches[0].astype(bool)


def main(store,root):
    import cv2
    from instance_geometry import plan
    from rgbd_evidence import assess,load_frame,unknown
    cv2.setNumThreads(1)
    with contextlib.redirect_stdout(sys.stderr):
        segment=VideoSegmenter(root) if (root/'model'/'model.safetensors').is_file() else Segmenter(root)
    for line in sys.stdin:
        args=json.loads(line)
        before=segment.calls
        try:
            with contextlib.redirect_stdout(sys.stderr):
                if isinstance(segment,VideoSegmenter):
                    value=segment.stream(store,args)
                else:
                    value=(plan(store,args,load_frame,segment) if 'operation' in args else
                           assess(store,args,segment))
        except (ValueError,KeyError,TypeError,OSError,RuntimeError,cv2.error) as exc:
            value=unknown(str(exc))
        value.update(segmentation_backend=getattr(segment,'backend','sam3_video'),sam3_inferences=segment.calls-before)
        print(json.dumps(value,allow_nan=False),flush=True)


if __name__=='__main__':main(*map(Path,sys.argv[1:]))

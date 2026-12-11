"""Kernel-owned image segmenter for the registered RGB-D capabilities."""
import contextlib
import json
from pathlib import Path
import sys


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
        segment=Segmenter(root)
    for line in sys.stdin:
        args=json.loads(line)
        before=segment.calls
        try:
            with contextlib.redirect_stdout(sys.stderr):
                value=(plan(store,args,load_frame,segment) if 'operation' in args else
                       assess(store,args,segment))
        except (ValueError,KeyError,TypeError,OSError,RuntimeError,cv2.error) as exc:
            value=unknown(str(exc))
        value.update(segmentation_backend=segment.backend,sam3_inferences=segment.calls-before)
        print(json.dumps(value,allow_nan=False),flush=True)


if __name__=='__main__':main(*map(Path,sys.argv[1:]))

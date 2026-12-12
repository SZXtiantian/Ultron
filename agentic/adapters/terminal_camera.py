"""Decode a finalized public sensor recording under the owned Perception operation."""
import json
from pathlib import Path
import sys
import cv2

if __name__=="__main__":
    path,out,prior=sys.argv[1:]
    cap=cv2.VideoCapture(path)
    try:
        frames=int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if frames-1<=int(prior):raise ValueError("no_post_command_frame")
        cap.set(cv2.CAP_PROP_POS_FRAMES,frames-1)
        ok,image=cap.read()
        if not ok or int(cap.get(cv2.CAP_PROP_POS_FRAMES))!=frames:raise ValueError("incomplete_terminal_frame")
        if not cv2.imwrite(str(Path(out)/'frame.jpg'),image):raise OSError("terminal_image_write_failed")
        print(json.dumps(dict(step=frames-1,width=image.shape[1],height=image.shape[0])))
    finally:cap.release()

"""Read public RGB frames produced during the last owned command; never step the environment."""
import json
import sys
from pathlib import Path

import cv2
import numpy as np


def terminal_image(path, before, view):
    capture = cv2.VideoCapture(path)
    try:
        final = int(capture.get(cv2.CAP_PROP_FRAME_COUNT)) - 1
        if final <= before:
            raise ValueError("no_post_command_frame")
        indices = [final]
        if view == "sequence":
            # Three samples from this command, including the last available sensor exposure.
            indices = sorted({before + 1, (before + final + 1) // 2, final})
        frames = []
        for step in indices:
            capture.set(cv2.CAP_PROP_POS_FRAMES, step)
            ok, frame = capture.read()
            if not ok or int(capture.get(cv2.CAP_PROP_POS_FRAMES)) != step + 1:
                raise ValueError("incomplete_terminal_frame")
            frames.append(frame)
        return np.concatenate(frames, axis=1), indices
    finally:
        capture.release()


if __name__ == "__main__":
    path, out, prior, *mode = sys.argv[1:]
    view = mode[0] if mode else "final"
    if view not in ("final", "sequence"):
        raise ValueError("unknown view")
    image, steps = terminal_image(path, int(prior), view)
    if not cv2.imwrite(str(Path(out) / "frame.jpg"), image):
        raise OSError("terminal_image_write_failed")
    print(json.dumps(dict(step=steps[-1], observed_steps=steps, view=view,
                          width=image.shape[1], height=image.shape[0])))

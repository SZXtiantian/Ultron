"""Small geometry helpers with no ROS, model or vendor dependency."""
import math


def rotation(quaternion):
    x, y, z, w = quaternion
    length = math.sqrt(x*x + y*y + z*z + w*w)
    if not math.isfinite(length) or length < 1e-6:
        raise ValueError("Invalid transform quaternion")
    x, y, z, w = (v / length for v in (x, y, z, w))
    return [[1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)],
            [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)],
            [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]]



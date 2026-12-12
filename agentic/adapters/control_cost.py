"""LADDER Cartesian controller interpolation and single-command feasibility."""
from math import acos,ceil,dist


def interpolation_steps(distance_m, rotation_rad, speed_scale, max_step_m):
    factor=1.5/speed_scale if speed_scale<1 else 1.
    return max(1,ceil(factor*distance_m/max_step_m),ceil(factor*rotation_rad/.2))


def interpolation_fits(start, end, start_q, end_q, speed, control):
    """Each Cartesian command must fit the controller's unchanged 40-sample limit."""
    dot=min(1.,abs(sum(a*b for a,b in zip(start_q,end_q))))
    return interpolation_steps(dist(start,end),2*acos(dot),speed,control['max_step_m']) <= 40

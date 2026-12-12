"""LADDER Cartesian controller interpolation and single-command feasibility."""
from math import acos,ceil,dist


def interpolation_steps(distance_m, rotation_rad, speed_scale, max_step_m):
    # Same per-command bounds as SimRobot._sample_count (composition profile).
    return max(1,ceil(distance_m/(max_step_m*speed_scale)),ceil(rotation_rad/(.2*speed_scale)))


def interpolation_fits(start, end, start_q, end_q, speed, control):
    """Each Cartesian command must fit the controller's unchanged 40-sample limit."""
    dot=min(1.,abs(sum(a*b for a,b in zip(start_q,end_q))))
    return interpolation_steps(dist(start,end),2*acos(dot),speed,control['max_step_m']) <= 40

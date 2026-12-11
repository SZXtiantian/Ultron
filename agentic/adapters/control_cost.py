"""LADDER Cartesian controller interpolation and dry-run physical control costs."""
from math import acos,ceil,dist


def interpolation_steps(distance_m, rotation_rad, speed_scale, max_step_m):
    factor=1.5/speed_scale if speed_scale<1 else 1.
    return max(1,ceil(factor*distance_m/max_step_m),ceil(factor*rotation_rad/.2))


def move_steps(start, end, start_q, end_q, speed, control):
    dot=min(1.,abs(sum(a*b for a,b in zip(start_q,end_q))))
    samples=interpolation_steps(dist(start,end),2*acos(dot),speed,control['max_step_m'])
    return min(40,samples+control['settle_estimate']), samples<=40

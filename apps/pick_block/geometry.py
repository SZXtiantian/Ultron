"""Wood-block component geometry owned by this App."""
from collections import defaultdict
from itertools import product
import math
import statistics

def clusters(points, voxel=0.008, minimum=30):
    cells = defaultdict(list)
    for point in points:
        if not all(math.isfinite(float(v)) for v in point):
            continue
        cells[tuple(math.floor(float(v) / voxel) for v in point)].append(point)
    result = []
    offsets = [v for v in product((-1, 0, 1), repeat=3) if v != (0, 0, 0)]
    while cells:
        origin = next(iter(cells)); queue = [origin]; collected = []
        while queue:
            cell = queue.pop()
            values = cells.pop(cell, None)
            if values is None:
                continue
            collected.extend(values)
            queue.extend(tuple(cell[i] + offset[i] for i in range(3)) for offset in offsets
                         if tuple(cell[i] + offset[i] for i in range(3)) in cells)
        if len(collected) < minimum:
            continue
        axes = list(zip(*collected))
        size = [max(values)-min(values) for values in axes]
        if max(size) > 0.085 or max(size) < 0.005:
            continue
        result.append({"position_m": [float(statistics.median(values)) for values in axes],
                       "size_m": [float(v) for v in size], "points": len(collected)})
    return result


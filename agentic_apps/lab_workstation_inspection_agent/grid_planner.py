from __future__ import annotations

import heapq
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .errors import POSE_UNAVAILABLE, ROUTE_PLANNING_FAILED
from .models import Pose2D
from .route import RouteError


DEFAULT_MAP_YAML = Path(__file__).resolve().parent / "maps" / "map_01_clean_v3.yaml"


@dataclass(frozen=True)
class GridPath:
    start: tuple[int, int]
    goal: tuple[int, int]
    points: list[tuple[int, int]]
    distance_m: float


class OccupancyGridPlanner:
    def __init__(
        self,
        *,
        width: int,
        height: int,
        resolution: float,
        origin: tuple[float, float, float],
        free_cells: set[tuple[int, int]],
        inflation_radius_m: float = 0.2,
    ) -> None:
        self.width = width
        self.height = height
        self.resolution = float(resolution)
        self.origin = origin
        self.free_cells = set(free_cells)
        self.inflation_radius_m = float(inflation_radius_m)
        self.traversable_cells = self._inflate_free_space(inflation_radius_m)

    @classmethod
    def from_map_yaml(cls, path: str | Path = DEFAULT_MAP_YAML, *, inflation_radius_m: float = 0.2) -> "OccupancyGridPlanner":
        map_yaml = Path(path).expanduser().resolve()
        with map_yaml.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        image_path = Path(str(data["image"]))
        if not image_path.is_absolute():
            image_path = map_yaml.parent / image_path
        width, height, pixels = _read_pgm(image_path)
        free_cells = {
            (x, y)
            for y in range(height)
            for x in range(width)
            if pixels[y * width + x] >= 250
        }
        origin_raw = list(data.get("origin") or [0.0, 0.0, 0.0])
        origin = (float(origin_raw[0]), float(origin_raw[1]), float(origin_raw[2] if len(origin_raw) > 2 else 0.0))
        return cls(
            width=width,
            height=height,
            resolution=float(data.get("resolution", 0.05)),
            origin=origin,
            free_cells=free_cells,
            inflation_radius_m=inflation_radius_m,
        )

    def path_between(self, start: Pose2D, goal: Pose2D) -> GridPath:
        start_px = self.nearest_traversable(self.world_to_pixel(start))
        goal_px = self.nearest_traversable(self.world_to_pixel(goal))
        points = self._astar(start_px, goal_px)
        return GridPath(start_px, goal_px, points, self._path_distance_m(points))

    def distance_between(self, start: Pose2D, goal: Pose2D) -> float:
        return self.path_between(start, goal).distance_m

    def world_to_pixel(self, pose: Pose2D) -> tuple[int, int]:
        if pose.x is None or pose.y is None:
            raise RouteError(POSE_UNAVAILABLE, "pose requires x and y")
        px = int(round((float(pose.x) - self.origin[0]) / self.resolution))
        py_from_bottom = int(round((float(pose.y) - self.origin[1]) / self.resolution))
        py = self.height - 1 - py_from_bottom
        return px, py

    def nearest_traversable(self, point: tuple[int, int], *, max_radius_px: int = 24) -> tuple[int, int]:
        if point in self.traversable_cells:
            return point
        best: tuple[int, int] | None = None
        best_dist = math.inf
        x0, y0 = point
        for radius in range(1, max_radius_px + 1):
            for y in range(y0 - radius, y0 + radius + 1):
                for x in range(x0 - radius, x0 + radius + 1):
                    candidate = (x, y)
                    if candidate not in self.traversable_cells:
                        continue
                    dist = math.hypot(x - x0, y - y0)
                    if dist < best_dist:
                        best = candidate
                        best_dist = dist
            if best is not None:
                return best
        raise RouteError(ROUTE_PLANNING_FAILED, f"no traversable grid cell near {point}")

    def _inflate_free_space(self, inflation_radius_m: float) -> set[tuple[int, int]]:
        radius_px = max(0, int(math.ceil(float(inflation_radius_m) / self.resolution)))
        if radius_px <= 0:
            return set(self.free_cells)
        occupied_or_unknown = {
            (x, y)
            for y in range(self.height)
            for x in range(self.width)
            if (x, y) not in self.free_cells
        }
        blocked = set(occupied_or_unknown)
        radius_sq = radius_px * radius_px
        for ox, oy in occupied_or_unknown:
            for dy in range(-radius_px, radius_px + 1):
                for dx in range(-radius_px, radius_px + 1):
                    if dx * dx + dy * dy > radius_sq:
                        continue
                    x = ox + dx
                    y = oy + dy
                    if 0 <= x < self.width and 0 <= y < self.height:
                        blocked.add((x, y))
        return {
            (x, y)
            for y in range(self.height)
            for x in range(self.width)
            if (x, y) in self.free_cells and (x, y) not in blocked
        }

    def _astar(self, start: tuple[int, int], goal: tuple[int, int]) -> list[tuple[int, int]]:
        def heuristic(a: tuple[int, int], b: tuple[int, int]) -> float:
            return math.hypot(a[0] - b[0], a[1] - b[1])

        open_heap: list[tuple[float, float, tuple[int, int]]] = [(heuristic(start, goal), 0.0, start)]
        came_from: dict[tuple[int, int], tuple[int, int]] = {}
        cost_so_far = {start: 0.0}
        closed: set[tuple[int, int]] = set()
        while open_heap:
            _priority, current_cost, current = heapq.heappop(open_heap)
            if current in closed:
                continue
            if current == goal:
                return _reconstruct_path(came_from, current)
            closed.add(current)
            for nxt, step_cost in self._neighbors(current):
                new_cost = current_cost + step_cost
                if new_cost < cost_so_far.get(nxt, math.inf):
                    cost_so_far[nxt] = new_cost
                    came_from[nxt] = current
                    heapq.heappush(open_heap, (new_cost + heuristic(nxt, goal), new_cost, nxt))
        raise RouteError(ROUTE_PLANNING_FAILED, f"no obstacle-free grid path from {start} to {goal}")

    def _neighbors(self, point: tuple[int, int]) -> list[tuple[tuple[int, int], float]]:
        x, y = point
        result: list[tuple[tuple[int, int], float]] = []
        for dx, dy, step_cost in [
            (-1, 0, 1.0),
            (1, 0, 1.0),
            (0, -1, 1.0),
            (0, 1, 1.0),
            (-1, -1, math.sqrt(2.0)),
            (1, -1, math.sqrt(2.0)),
            (-1, 1, math.sqrt(2.0)),
            (1, 1, math.sqrt(2.0)),
        ]:
            nxt = (x + dx, y + dy)
            if nxt not in self.traversable_cells:
                continue
            if dx and dy:
                if (x + dx, y) not in self.traversable_cells or (x, y + dy) not in self.traversable_cells:
                    continue
            result.append((nxt, step_cost))
        return result

    def _path_distance_m(self, points: list[tuple[int, int]]) -> float:
        total = 0.0
        for a, b in zip(points, points[1:]):
            total += math.hypot(a[0] - b[0], a[1] - b[1]) * self.resolution
        return total


def _read_pgm(path: Path) -> tuple[int, int, bytes]:
    data = path.read_bytes()
    tokens: list[bytes] = []
    index = 0
    while len(tokens) < 4:
        while index < len(data) and data[index] in b" \t\r\n":
            index += 1
        if index < len(data) and data[index] == ord("#"):
            while index < len(data) and data[index] not in b"\r\n":
                index += 1
            continue
        start = index
        while index < len(data) and data[index] not in b" \t\r\n":
            index += 1
        tokens.append(data[start:index])
    magic, width_raw, height_raw, max_value_raw = tokens
    if magic != b"P5":
        raise RouteError(ROUTE_PLANNING_FAILED, f"unsupported PGM format: {magic.decode(errors='ignore')}")
    width = int(width_raw)
    height = int(height_raw)
    max_value = int(max_value_raw)
    if max_value > 255:
        raise RouteError(ROUTE_PLANNING_FAILED, "16-bit PGM maps are not supported")
    while index < len(data) and data[index] in b" \t\r\n":
        index += 1
    pixels = data[index : index + width * height]
    if len(pixels) != width * height:
        raise RouteError(ROUTE_PLANNING_FAILED, f"PGM pixel count mismatch: {path}")
    return width, height, pixels


def _reconstruct_path(came_from: dict[tuple[int, int], tuple[int, int]], current: tuple[int, int]) -> list[tuple[int, int]]:
    points = [current]
    while current in came_from:
        current = came_from[current]
        points.append(current)
    points.reverse()
    return points

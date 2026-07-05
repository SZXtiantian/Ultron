from __future__ import annotations

import math
import re
from collections.abc import Iterable
from typing import Any, Callable

from .errors import INVALID_SPEED_PROFILE, INVALID_TARGET, POSE_UNAVAILABLE, ROUTE_PLANNING_FAILED
from .models import PlaceTarget, Pose2D, RoutePlan, RouteStep


ALL_WORKSTATIONS = [f"工位{i}" for i in range(1, 11)]
BOTTOM_ROW = [f"工位{i}" for i in range(1, 7)]
TOP_ROW = [f"工位{i}" for i in range(7, 11)]
SPEED_PROFILES = {
    "workstation_slow": {"max_linear_mps": 0.20, "max_angular_radps": 0.60},
    "normal": {"max_linear_mps": 0.35, "max_angular_radps": 0.80},
}


class RouteError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def parse_targets(targets: str | Iterable[str] | None) -> list[str]:
    if targets is None:
        return list(ALL_WORKSTATIONS)
    if isinstance(targets, str):
        raw = targets.strip()
        if not raw or raw.lower() == "all" or raw in {"全部", "所有", "全部工位"}:
            return list(ALL_WORKSTATIONS)
        if raw in {"上排", "上排工位"}:
            return list(TOP_ROW)
        if raw in {"下排", "下排工位"}:
            return list(BOTTOM_ROW)
        range_match = re.fullmatch(r"工位\s*(\d+)\s*[-到至]\s*工位?\s*(\d+)", raw)
        if range_match:
            start = int(range_match.group(1))
            end = int(range_match.group(2))
            step = 1 if start <= end else -1
            return _dedupe([f"工位{i}" for i in range(start, end + step, step)])
        numbered_workstations = _parse_numbered_workstations(raw)
        if numbered_workstations:
            return numbered_workstations
        tokens = [token.strip() for token in re.split(r"[,，、\s]+", raw) if token.strip()]
        return _dedupe([_normalize_target_token(token) for token in tokens])
    return _dedupe([str(item).strip() for item in targets if str(item).strip()])


def validate_targets(names: list[str]) -> list[str]:
    invalid = [name for name in names if name not in ALL_WORKSTATIONS]
    if invalid:
        raise RouteError(INVALID_TARGET, f"invalid workstation target(s): {', '.join(invalid)}")
    if not names:
        raise RouteError(INVALID_TARGET, "at least one workstation target is required")
    return names


def validate_speed_profile(name: str) -> dict[str, float]:
    if name not in SPEED_PROFILES:
        raise RouteError(INVALID_SPEED_PROFILE, f"unknown speed profile: {name}")
    return dict(SPEED_PROFILES[name])


def pose_from_mapping(data: dict[str, Any], *, frame_id: str = "map") -> Pose2D:
    if not data or "x" not in data or "y" not in data:
        raise RouteError(POSE_UNAVAILABLE, "pose requires x and y")
    return Pose2D(
        x=float(data["x"]),
        y=float(data["y"]),
        yaw=float(data.get("yaw", 0.0)),
        frame_id=str(data.get("frame_id", frame_id)),
    )


def place_target_from_ref(place: Any) -> PlaceTarget:
    pose_data = dict(getattr(place, "pose", {}) or {})
    frame_id = str(getattr(place, "frame_id", pose_data.get("frame_id", "map")))
    pose = pose_from_mapping(pose_data, frame_id=frame_id)
    metadata = dict(getattr(place, "metadata", {}) or {})
    return PlaceTarget(
        name=str(getattr(place, "name", "")),
        place_id=str(getattr(place, "id", getattr(place, "name", ""))),
        pose=pose,
        allowed=bool(getattr(place, "allowed", True)),
        place_type=str(metadata.get("type", "")),
        metadata=metadata,
    )


def plan_global_route(
    *,
    start_pose: Pose2D,
    targets: list[PlaceTarget],
    return_to: PlaceTarget | None = None,
    route_mode: str = "global_shortest",
    cost_model: str = "euclidean",
    cost_lookup: Callable[[Pose2D, Pose2D], float] | None = None,
    planner_metadata: dict[str, Any] | None = None,
) -> RoutePlan:
    if route_mode not in {"global_shortest", "llm_semantic", "user_order"}:
        raise RouteError(ROUTE_PLANNING_FAILED, f"unsupported route mode: {route_mode}")
    if cost_model not in {"euclidean", "occupancy_grid_astar"}:
        raise RouteError(ROUTE_PLANNING_FAILED, f"unsupported cost model: {cost_model}")
    if cost_model == "occupancy_grid_astar" and cost_lookup is None:
        raise RouteError(ROUTE_PLANNING_FAILED, "occupancy_grid_astar requires a cost lookup")
    if not targets:
        steps = [_return_step(return_to, 1, _cost(start_pose, return_to.pose, cost_lookup))] if return_to else []
        return RoutePlan(
            route_mode,
            cost_model,
            start_pose,
            steps,
            return_to.name if return_to else None,
            sum(s.estimated_distance_from_previous_m for s in steps),
            dict(planner_metadata or {}),
        )

    if route_mode == "global_shortest":
        order = _held_karp_order(start_pose, targets, return_to, cost_lookup)
        ordered_targets = [targets[index] for index in order]
    else:
        ordered_targets = list(targets)
    steps: list[RouteStep] = []
    previous_pose = start_pose
    total = 0.0
    for index, target in enumerate(ordered_targets, start=1):
        leg = _cost(previous_pose, target.pose, cost_lookup)
        total += leg
        steps.append(RouteStep(index, target.name, target.place_id, leg, inspect=True))
        previous_pose = target.pose
    if return_to is not None:
        leg = _cost(previous_pose, return_to.pose, cost_lookup)
        total += leg
        steps.append(_return_step(return_to, len(steps) + 1, leg))
    return RoutePlan(route_mode, cost_model, start_pose, steps, return_to.name if return_to else None, total, dict(planner_metadata or {}))


def distance(a: Pose2D, b: Pose2D) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def _held_karp_order(
    start_pose: Pose2D,
    targets: list[PlaceTarget],
    return_to: PlaceTarget | None,
    cost_lookup: Callable[[Pose2D, Pose2D], float] | None = None,
) -> list[int]:
    count = len(targets)
    if count == 1:
        return [0]
    dp: dict[tuple[int, int], tuple[float, int | None]] = {}
    for index, target in enumerate(targets):
        dp[(1 << index, index)] = (_cost(start_pose, target.pose, cost_lookup), None)

    for mask in range(1 << count):
        for last in range(count):
            current = dp.get((mask, last))
            if current is None:
                continue
            current_cost, _ = current
            for nxt in range(count):
                if mask & (1 << nxt):
                    continue
                new_mask = mask | (1 << nxt)
                new_cost = current_cost + _cost(targets[last].pose, targets[nxt].pose, cost_lookup)
                best = dp.get((new_mask, nxt))
                if best is None or new_cost < best[0]:
                    dp[(new_mask, nxt)] = (new_cost, last)

    full_mask = (1 << count) - 1
    best_last = 0
    best_total = math.inf
    for last in range(count):
        total = dp[(full_mask, last)][0]
        if return_to is not None:
            total += _cost(targets[last].pose, return_to.pose, cost_lookup)
        if total < best_total:
            best_total = total
            best_last = last

    order: list[int] = []
    mask = full_mask
    last: int | None = best_last
    while last is not None:
        order.append(last)
        _, previous = dp[(mask, last)]
        mask &= ~(1 << last)
        last = previous
    order.reverse()
    return order


def _return_step(place: PlaceTarget | None, index: int, leg: float) -> RouteStep:
    if place is None:
        raise RouteError(ROUTE_PLANNING_FAILED, "return step requires a place")
    return RouteStep(index, place.name, place.place_id, leg, inspect=False)


def _cost(a: Pose2D, b: Pose2D, cost_lookup: Callable[[Pose2D, Pose2D], float] | None) -> float:
    return float(cost_lookup(a, b)) if cost_lookup is not None else distance(a, b)


def _dedupe(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        if value and value not in seen:
            result.append(value)
            seen.add(value)
    return result


def _parse_numbered_workstations(raw: str) -> list[str]:
    if "工位" not in raw and "巡检" not in raw and "号" not in raw:
        return []
    numbers = [int(item) for item in re.findall(r"\d+", raw)]
    if not numbers:
        return []
    return _dedupe([f"工位{number}" for number in numbers])


def _normalize_target_token(token: str) -> str:
    match = re.fullmatch(r"(?:工位)?\s*(\d+)\s*(?:号)?(?:工位)?", token)
    if match:
        return f"工位{int(match.group(1))}"
    return token

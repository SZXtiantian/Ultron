from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class Pose2D:
    x: float
    y: float
    yaw: float = 0.0
    frame_id: str = "map"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PlaceTarget:
    name: str
    place_id: str
    pose: Pose2D
    allowed: bool = True
    place_type: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "place_id": self.place_id,
            "pose": self.pose.to_dict(),
            "allowed": self.allowed,
            "place_type": self.place_type,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class RouteStep:
    index: int
    place_name: str
    place_id: str
    estimated_distance_from_previous_m: float
    inspect: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RoutePlan:
    route_mode: str
    cost_model: str
    start_pose: Pose2D
    steps: list[RouteStep]
    return_to: str | None
    total_estimated_distance_m: float
    planner_metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def route(self) -> list[str]:
        return [step.place_name for step in self.steps]

    def to_dict(self) -> dict[str, Any]:
        return {
            "route_mode": self.route_mode,
            "cost_model": self.cost_model,
            "start_pose": self.start_pose.to_dict(),
            "route": self.route,
            "steps": [step.to_dict() for step in self.steps],
            "return_to": self.return_to,
            "total_estimated_distance_m": round(self.total_estimated_distance_m, 3),
            "planner_metadata": dict(self.planner_metadata),
        }

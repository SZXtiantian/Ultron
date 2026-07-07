from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .errors import SchedulerError
from .task_graph import TaskGraph


PHOTO_KEYWORDS = ("拍照", "照片", "相机", "图片", "photo", "camera", "picture", "image")
CAMERA_MOTION_KEYWORDS = ("右转", "左转", "上抬", "下压", "抬起", "抬高", "yaw", "pitch", "度")
INSPECTION_KEYWORDS = ("检查", "巡检", "工位", "工作站", "workstation", "inspect", "inspection")
STOP_KEYWORDS = ("停止", "急停", "停下", "stop", "emergency stop")


@dataclass(frozen=True)
class GoalCoverageResult:
    success: bool
    error_code: str = ""
    reason: str = ""
    metadata: dict[str, Any] | None = None


def validate_goal_coverage(graph: TaskGraph) -> GoalCoverageResult:
    root_goal = str(graph.root_goal or "")
    capabilities = {node.capability for node in graph.nodes.values()}
    requirements = goal_coverage_requirements(root_goal)
    is_robot_task = any(requirements.values())
    report_only = len(graph.nodes) == 1 and capabilities == {"report.say"}
    if report_only and is_robot_task:
        return _coverage_error(
            graph,
            requirements=requirements,
            missing=sorted(_required_capabilities_for_requirements(requirements)),
            reason="robot goal cannot be represented by a report-only DAG",
        )

    missing: set[str] = set()
    if requirements.get("photo") and "perception.capture_photo" not in capabilities:
        missing.add("perception.capture_photo")
    if requirements.get("camera_motion") and not ({"arm.move_camera_pose", "arm.move_named"} & capabilities):
        missing.add("arm.move_camera_pose")
    if requirements.get("inspection"):
        if "world.resolve_place" not in capabilities:
            missing.add("world.resolve_place")
        if "robot.navigate_to" not in capabilities:
            missing.add("robot.navigate_to")
        if not ({"robot.inspect_area", "perception.capture_photo"} & capabilities):
            missing.add("robot.inspect_area")
    if requirements.get("stop") and "robot.stop" not in capabilities:
        missing.add("robot.stop")
    if missing:
        if not _requires_full_coverage_enforcement(graph):
            return GoalCoverageResult(True)
        return _coverage_error(graph, requirements=requirements, missing=sorted(missing), reason="task graph does not cover required robot goal capabilities")
    return GoalCoverageResult(True)


def raise_for_goal_coverage(graph: TaskGraph) -> None:
    result = validate_goal_coverage(graph)
    if not result.success:
        raise SchedulerError(result.error_code, result.reason, dict(result.metadata or {}))


def goal_coverage_requirements(goal: str) -> dict[str, bool]:
    normalized = _normalize(goal)
    return {
        "photo": _contains_any(normalized, PHOTO_KEYWORDS),
        "camera_motion": _contains_any(normalized, CAMERA_MOTION_KEYWORDS),
        "inspection": _contains_any(normalized, INSPECTION_KEYWORDS),
        "stop": _contains_any(normalized, STOP_KEYWORDS),
    }


def is_multi_app_robot_goal(goal: str) -> bool:
    requirements = goal_coverage_requirements(goal)
    normalized = _normalize(goal)
    sequenced = any(token in normalized for token in ("先", "再", "然后", "之后", "then", "after"))
    return bool(sequenced and requirements.get("inspection") and (requirements.get("photo") or requirements.get("camera_motion")))


def _coverage_error(
    graph: TaskGraph,
    *,
    requirements: dict[str, bool],
    missing: list[str],
    reason: str,
) -> GoalCoverageResult:
    return GoalCoverageResult(
        False,
        "SCHEDULER_GOAL_COVERAGE_INVALID",
        reason,
        {
            "task_graph_id": graph.task_graph_id,
            "root_goal_sha256": _stable_text_hash(graph.root_goal),
            "capabilities": sorted(node.capability for node in graph.nodes.values()),
            "coverage_requirements": {key: value for key, value in requirements.items() if value},
            "missing_capabilities": missing,
        },
    )


def _required_capabilities_for_requirements(requirements: dict[str, bool]) -> set[str]:
    required: set[str] = set()
    if requirements.get("photo"):
        required.add("perception.capture_photo")
    if requirements.get("camera_motion"):
        required.add("arm.move_camera_pose")
    if requirements.get("inspection"):
        required.update({"world.resolve_place", "robot.navigate_to", "robot.inspect_area"})
    if requirements.get("stop"):
        required.add("robot.stop")
    return required


def _normalize(value: str) -> str:
    return "".join(str(value or "").lower().split())


def _contains_any(normalized: str, keywords: tuple[str, ...]) -> bool:
    return any(keyword.lower().replace(" ", "") in normalized for keyword in keywords)


def _requires_full_coverage_enforcement(graph: TaskGraph) -> bool:
    known_apps = {"robot_photographer_agent", "lab_workstation_inspection_agent"}
    if graph.app_id in known_apps:
        return True
    if any(node.app_id in known_apps for node in graph.nodes.values()):
        return True
    if graph.planner_call_syscall_id:
        return True
    if graph.planner_model:
        return True
    return False


def _stable_text_hash(value: str) -> str:
    from .models import stable_hash_payload

    return stable_hash_payload({"text": value})

from __future__ import annotations

import re
from typing import Any

from agentic_os.kernel.system_call.models import monotonic_id

from .errors import SchedulerError
from .goal_coverage import goal_coverage_requirements, is_multi_app_robot_goal
from .models import EdgeType, QueryType
from .resources import ResourceRequest
from .task_graph import TaskGraph, TypedEdge
from .task_node import TaskNode


def compile_deterministic_task_graph(
    goal: str,
    *,
    agent_id: str,
    app_id: str,
    session_id: str,
    agent_name: str = "",
    user_goal_id: str = "",
    global_envelope: dict[str, Any] | None = None,
) -> TaskGraph | None:
    if is_multi_app_robot_goal(goal):
        if global_envelope:
            return _compile_multi_app_inspection_photo(
                goal,
                agent_id=agent_id,
                app_id=app_id,
                session_id=session_id,
                agent_name=agent_name or app_id,
                user_goal_id=user_goal_id,
                global_envelope=global_envelope,
            )
        raise SchedulerError(
            "SCHEDULER_MULTI_APP_DAG_UNSUPPORTED",
            "multi-app robot DAG requires a cross-graph/global DAG envelope",
            metadata={
                "upstream_error_code": "SCHEDULER_MULTI_APP_DAG_UNSUPPORTED",
                "app_id": app_id,
                "requires": ["cross_app_edges", "multi_acb_identity_model"],
            },
        )

    if _is_stop_goal(goal):
        return _build_graph(
            goal,
            agent_id=agent_id,
            app_id=app_id,
            session_id=session_id,
            agent_name=agent_name or app_id,
            user_goal_id=user_goal_id,
            nodes=[
                _robot_node("stop", "robot.stop", {"reason": "operator_requested"}, ["robot.stop"], []),
                _report_node("report", "Robot stop request submitted through Agentic Runtime."),
            ],
            edges=[("stop", "report")],
        )

    if app_id == "robot_photographer_agent":
        return _compile_robot_photographer(goal, agent_id=agent_id, app_id=app_id, session_id=session_id, agent_name=agent_name or app_id, user_goal_id=user_goal_id)
    if app_id == "lab_workstation_inspection_agent" and goal_coverage_requirements(goal).get("inspection"):
        return _compile_lab_inspection(goal, agent_id=agent_id, app_id=app_id, session_id=session_id, agent_name=agent_name or app_id, user_goal_id=user_goal_id)
    return None


def _compile_robot_photographer(
    goal: str,
    *,
    agent_id: str,
    app_id: str,
    session_id: str,
    agent_name: str,
    user_goal_id: str,
) -> TaskGraph | None:
    requirements = goal_coverage_requirements(goal)
    target = _extract_target(goal)
    angles = _extract_parametric_camera_angles(goal)
    if angles is not None and requirements.get("photo"):
        yaw_deg, pitch_deg = angles
        _validate_camera_angles(yaw_deg, pitch_deg)
        label = _camera_pose_label(yaw_deg, pitch_deg)
        return _build_graph(
            goal,
            agent_id=agent_id,
            app_id=app_id,
            session_id=session_id,
            agent_name=agent_name,
            user_goal_id=user_goal_id,
            nodes=[
                _robot_node(
                    "arm_move_camera_pose",
                    "arm.move_camera_pose",
                    {"yaw_deg": yaw_deg, "pitch_deg": pitch_deg, "timeout_s": 8},
                    ["arm.move.camera_pose"],
                    ["arm"],
                    safety={
                        "allow_cancel": True,
                        "require_estop_released": True,
                        "workspace_bounds_check": True,
                        "yaw_deg_range": [-90, 90],
                        "pitch_deg_range": [-30, 30],
                        "max_duration_s": 8,
                    },
                ),
                _robot_node(
                    "capture_photo",
                    "perception.capture_photo",
                    {"target": target, "label": label, "timeout_s": 5},
                    ["perception.capture"],
                    ["camera"],
                    safety={"allow_cancel": True, "camera_target_allowlist": True, "max_duration_s": 20},
                ),
                _robot_node(
                    "arm_home",
                    "arm.move_named",
                    {"name": "arm_home", "timeout_s": 8},
                    ["arm.move.named"],
                    ["arm"],
                    safety={"allow_cancel": True, "require_estop_released": True, "named_action_allowlist": True, "max_duration_s": 8},
                ),
                _report_node("report", "Camera pose photo sequence completed."),
            ],
            edges=[("arm_move_camera_pose", "capture_photo"), ("capture_photo", "arm_home"), ("arm_home", "report")],
        )
    if requirements.get("camera_motion") and requirements.get("photo") and angles is None:
        action = "camera_pitch_up_15" if any(token in goal for token in ("抬起", "抬高", "上抬")) else "camera_center"
        return _compile_named_camera_capture(goal, action, target, agent_id=agent_id, app_id=app_id, session_id=session_id, agent_name=agent_name, user_goal_id=user_goal_id)
    if _is_multi_angle_goal(goal):
        return _compile_multi_angle_capture(goal, target, agent_id=agent_id, app_id=app_id, session_id=session_id, agent_name=agent_name, user_goal_id=user_goal_id)
    if requirements.get("photo"):
        return _build_graph(
            goal,
            agent_id=agent_id,
            app_id=app_id,
            session_id=session_id,
            agent_name=agent_name,
            user_goal_id=user_goal_id,
            nodes=[
                _robot_node(
                    "capture_photo",
                    "perception.capture_photo",
                    {"target": target, "label": "photo", "timeout_s": 5},
                    ["perception.capture"],
                    ["camera"],
                    safety={"allow_cancel": True, "camera_target_allowlist": True, "max_duration_s": 20},
                ),
                _report_node("report", "Photo captured through Agentic Runtime."),
            ],
            edges=[("capture_photo", "report")],
        )
    return None


def _compile_named_camera_capture(
    goal: str,
    action: str,
    target: str,
    *,
    agent_id: str,
    app_id: str,
    session_id: str,
    agent_name: str,
    user_goal_id: str,
) -> TaskGraph:
    return _build_graph(
        goal,
        agent_id=agent_id,
        app_id=app_id,
        session_id=session_id,
        agent_name=agent_name,
        user_goal_id=user_goal_id,
        nodes=[
            _robot_node("arm_move_named", "arm.move_named", {"name": action, "timeout_s": 8}, ["arm.move.named"], ["arm"], safety={"allow_cancel": True, "named_action_allowlist": True, "max_duration_s": 8}),
            _robot_node("capture_photo", "perception.capture_photo", {"target": target, "label": f"after_{action}", "timeout_s": 5}, ["perception.capture"], ["camera"], safety={"allow_cancel": True, "camera_target_allowlist": True, "max_duration_s": 20}),
            _report_node("report", "Named camera photo sequence completed."),
        ],
        edges=[("arm_move_named", "capture_photo"), ("capture_photo", "report")],
    )


def _compile_multi_angle_capture(
    goal: str,
    target: str,
    *,
    agent_id: str,
    app_id: str,
    session_id: str,
    agent_name: str,
    user_goal_id: str,
) -> TaskGraph:
    nodes: list[dict[str, Any]] = []
    edges: list[tuple[str, str]] = []
    previous = ""
    for index, action in enumerate(["camera_yaw_left_15", "camera_yaw_right_15", "camera_pitch_up_15", "arm_home"], start=1):
        move_id = f"arm_move_named_{index}"
        nodes.append(_robot_node(move_id, "arm.move_named", {"name": action, "timeout_s": 8}, ["arm.move.named"], ["arm"], safety={"allow_cancel": True, "named_action_allowlist": True, "max_duration_s": 8}))
        if previous:
            edges.append((previous, move_id))
        previous = move_id
        if action != "arm_home":
            capture_id = f"capture_photo_{index}"
            nodes.append(_robot_node(capture_id, "perception.capture_photo", {"target": target, "label": action, "timeout_s": 5}, ["perception.capture"], ["camera"], safety={"allow_cancel": True, "camera_target_allowlist": True, "max_duration_s": 20}))
            edges.append((previous, capture_id))
            previous = capture_id
    nodes.append(_report_node("report", "Multi-angle photo sequence completed; verification should compare captured evidence."))
    edges.append((previous, "report"))
    return _build_graph(goal, agent_id=agent_id, app_id=app_id, session_id=session_id, agent_name=agent_name, user_goal_id=user_goal_id, nodes=nodes, edges=edges)


def _compile_lab_inspection(
    goal: str,
    *,
    agent_id: str,
    app_id: str,
    session_id: str,
    agent_name: str,
    user_goal_id: str,
) -> TaskGraph:
    place = _extract_target(goal)
    return _build_graph(
        goal,
        agent_id=agent_id,
        app_id=app_id,
        session_id=session_id,
        agent_name=agent_name,
        user_goal_id=user_goal_id,
        nodes=[
            _robot_node("robot_get_state", "robot.get_state", {}, ["robot.state.read"], [], safety={"allow_cancel": False, "require_estop_released": False}),
            _robot_node("world_resolve_place", "world.resolve_place", {"name": place}, ["world.read"], [], safety={"allow_cancel": False, "require_known_place": False}),
            _robot_node(
                "robot_navigate_to",
                "robot.navigate_to",
                {"place": place, "timeout_s": 120},
                ["robot.move"],
                ["base"],
                safety={"allow_cancel": True, "require_estop_released": True, "require_known_place": True, "require_localized": True, "max_duration_s": 120},
            ),
            _robot_node(
                "robot_inspect_area",
                "robot.inspect_area",
                {"place": place, "timeout_s": 60},
                ["perception.inspect", "perception.capture", "robot.move"],
                ["camera"],
                safety={"allow_cancel": True, "require_known_place": True, "max_duration_s": 60},
            ),
            _report_node("report", f"Inspection request for {place} completed."),
        ],
        edges=[
            ("robot_get_state", "world_resolve_place"),
            ("world_resolve_place", "robot_navigate_to"),
            ("robot_navigate_to", "robot_inspect_area"),
            ("robot_inspect_area", "report"),
        ],
    )


def _compile_multi_app_inspection_photo(
    goal: str,
    *,
    agent_id: str,
    app_id: str,
    session_id: str,
    agent_name: str,
    user_goal_id: str,
    global_envelope: dict[str, Any],
) -> TaskGraph:
    place = _extract_target(goal)
    angles = _extract_parametric_camera_angles(goal) or (0.0, 0.0)
    yaw_deg, pitch_deg = angles
    _validate_camera_angles(yaw_deg, pitch_deg)
    inspection_identity = _envelope_identity(
        global_envelope,
        "inspection",
        {"agent_id": agent_id, "app_id": app_id, "session_id": session_id, "agent_name": agent_name or app_id},
    )
    photo_identity = _envelope_identity(
        global_envelope,
        "photo",
        {"agent_id": agent_id, "app_id": app_id, "session_id": session_id, "agent_name": agent_name or app_id},
    )
    envelope_id = str(global_envelope.get("envelope_id") or "")
    label = f"{_camera_pose_label(yaw_deg, pitch_deg)}_after_{place}"
    nodes = [
        _with_identity(
            _robot_node("robot_get_state", "robot.get_state", {}, ["robot.state.read"], [], safety={"allow_cancel": False, "require_estop_released": False}),
            inspection_identity,
            envelope_id=envelope_id,
            segment="inspection",
        ),
        _with_identity(
            _robot_node("world_resolve_place", "world.resolve_place", {"name": place}, ["world.read"], [], safety={"allow_cancel": False, "require_known_place": False}),
            inspection_identity,
            envelope_id=envelope_id,
            segment="inspection",
        ),
        _with_identity(
            _robot_node(
                "robot_navigate_to",
                "robot.navigate_to",
                {"place": place, "timeout_s": 120},
                ["robot.move"],
                ["base"],
                safety={"allow_cancel": True, "require_estop_released": True, "require_known_place": True, "require_localized": True, "max_duration_s": 120},
            ),
            inspection_identity,
            envelope_id=envelope_id,
            segment="inspection",
        ),
        _with_identity(
            _robot_node(
                "robot_inspect_area",
                "robot.inspect_area",
                {"place": place, "timeout_s": 60},
                ["perception.inspect", "perception.capture", "robot.move"],
                ["camera"],
                safety={"allow_cancel": True, "require_known_place": True, "max_duration_s": 60},
            ),
            inspection_identity,
            envelope_id=envelope_id,
            segment="inspection",
        ),
        _with_identity(
            _robot_node(
                "arm_move_camera_pose",
                "arm.move_camera_pose",
                {"yaw_deg": yaw_deg, "pitch_deg": pitch_deg, "timeout_s": 8},
                ["arm.move.camera_pose"],
                ["arm"],
                safety={
                    "allow_cancel": True,
                    "require_estop_released": True,
                    "workspace_bounds_check": True,
                    "yaw_deg_range": [-90, 90],
                    "pitch_deg_range": [-30, 30],
                    "max_duration_s": 8,
                },
            ),
            photo_identity,
            envelope_id=envelope_id,
            segment="photo",
        ),
        _with_identity(
            _robot_node(
                "capture_photo",
                "perception.capture_photo",
                {"target": place, "label": label, "timeout_s": 5},
                ["perception.capture"],
                ["camera"],
                safety={"allow_cancel": True, "camera_target_allowlist": True, "max_duration_s": 20},
            ),
            photo_identity,
            envelope_id=envelope_id,
            segment="photo",
        ),
        _with_identity(
            _robot_node(
                "arm_home",
                "arm.move_named",
                {"name": "arm_home", "timeout_s": 8},
                ["arm.move.named"],
                ["arm"],
                safety={"allow_cancel": True, "require_estop_released": True, "named_action_allowlist": True, "max_duration_s": 8},
            ),
            photo_identity,
            envelope_id=envelope_id,
            segment="photo",
        ),
        _with_identity(
            _report_node("report", f"Inspection and camera pose photo sequence for {place} completed."),
            inspection_identity,
            envelope_id=envelope_id,
            segment="report",
        ),
    ]
    graph = _build_graph(
        goal,
        agent_id=agent_id,
        app_id=app_id,
        session_id=session_id,
        agent_name=agent_name,
        user_goal_id=user_goal_id,
        nodes=nodes,
        edges=[
            ("robot_get_state", "world_resolve_place"),
            ("world_resolve_place", "robot_navigate_to"),
            ("robot_navigate_to", "robot_inspect_area"),
            ("robot_inspect_area", "arm_move_camera_pose"),
            ("arm_move_camera_pose", "capture_photo"),
            ("capture_photo", "arm_home"),
            ("arm_home", "report"),
        ],
    )
    graph.planner_model = "deterministic_scheduler_global_envelope_compiler"
    return graph


def _build_graph(
    goal: str,
    *,
    agent_id: str,
    app_id: str,
    session_id: str,
    agent_name: str,
    user_goal_id: str,
    nodes: list[dict[str, Any]],
    edges: list[tuple[str, str]],
) -> TaskGraph:
    graph_id = _graph_id(goal=goal, agent_id=agent_id, app_id=app_id, session_id=session_id, user_goal_id=user_goal_id)
    created_nodes = {
        spec["node_id"]: TaskNode.create(
            node_id=spec["node_id"],
            task_graph_id=graph_id,
            user_goal_id=user_goal_id,
            original_goal_id=user_goal_id,
            agent_id=str(spec.get("agent_id") or agent_id),
            agent_name=str(spec.get("agent_name") or agent_name),
            app_id=str(spec.get("app_id") or app_id),
            session_id=str(spec.get("session_id") or session_id),
            capability=spec["capability"],
            operation_type=spec.get("operation_type") or spec["capability"],
            query_type=spec.get("query_type") or QueryType.ROBOT_CAPABILITY,
            params=dict(spec.get("params") or {}),
            metadata={**dict(spec.get("metadata") or {}), "compiler": "deterministic_scheduler_dag_compiler"},
            resources=[ResourceRequest(resource_id=resource_id, mode="exclusive", reason=f"deterministic_compiler:{spec['capability']}") for resource_id in list(spec.get("resources") or [])],
            required_permissions=list(spec.get("required_permissions") or []),
            safety_constraints=dict(spec.get("safety_constraints") or {}),
            safety_class=str(spec.get("safety_class") or "normal"),
        )
        for spec in nodes
    }
    typed_edges = [
        TypedEdge(edge_id=f"edge_{source}_{target}", source_id=source, target_id=target, edge_type=EdgeType.PRECEDENCE, metadata={"compiler": "deterministic_scheduler_dag_compiler"})
        for source, target in edges
    ]
    graph = TaskGraph.create(
        task_graph_id=graph_id,
        user_goal_id=user_goal_id,
        root_goal=goal,
        agent_id=agent_id,
        app_id=app_id,
        session_id=session_id,
        nodes=created_nodes,
        edges=typed_edges,
    )
    graph.planner_model = "deterministic_scheduler_dag_compiler"
    graph.validated_schema_version = "task_graph.schema.json"
    return graph


def _robot_node(
    node_id: str,
    capability: str,
    params: dict[str, Any],
    required_permissions: list[str],
    resources: list[str],
    *,
    safety: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "node_id": node_id,
        "capability": capability,
        "operation_type": capability,
        "query_type": QueryType.ROBOT_CAPABILITY,
        "params": params,
        "required_permissions": required_permissions,
        "resources": resources,
        "safety_constraints": dict(safety or {}),
        "safety_class": "motion" if capability.startswith(("arm.", "robot.navigate_to")) else "normal",
    }


def _report_node(node_id: str, message: str) -> dict[str, Any]:
    return {
        "node_id": node_id,
        "capability": "report.say",
        "operation_type": "skill_call",
        "query_type": QueryType.SKILL,
        "params": {"message": message},
        "required_permissions": ["report.say"],
        "resources": [],
        "safety_constraints": {},
    }


def _envelope_identity(global_envelope: dict[str, Any], segment: str, fallback: dict[str, str]) -> dict[str, str]:
    agents = dict(global_envelope.get("agents") or {})
    identity = dict(agents.get(segment) or {})
    return {
        "agent_id": str(identity.get("agent_id") or fallback.get("agent_id") or ""),
        "app_id": str(identity.get("app_id") or fallback.get("app_id") or ""),
        "session_id": str(identity.get("session_id") or fallback.get("session_id") or ""),
        "agent_name": str(identity.get("agent_name") or identity.get("app_id") or fallback.get("agent_name") or fallback.get("app_id") or ""),
    }


def _with_identity(spec: dict[str, Any], identity: dict[str, str], *, envelope_id: str, segment: str) -> dict[str, Any]:
    metadata = {**dict(spec.get("metadata") or {}), "global_envelope_id": envelope_id, "global_envelope_segment": segment}
    return {**spec, **identity, "metadata": metadata}


def _extract_parametric_camera_angles(goal: str) -> tuple[float, float] | None:
    yaw = 0.0
    pitch = 0.0
    found = False
    left = re.search(r"左转\s*([0-9]+(?:\.[0-9]+)?)\s*度", goal)
    right = re.search(r"右转\s*([0-9]+(?:\.[0-9]+)?)\s*度", goal)
    up = re.search(r"(?:上抬|抬起|抬高)\s*([0-9]+(?:\.[0-9]+)?)\s*度", goal)
    down = re.search(r"下压\s*([0-9]+(?:\.[0-9]+)?)\s*度", goal)
    yaw_match = re.search(r"yaw\s*[:=]?\s*(-?[0-9]+(?:\.[0-9]+)?)", goal, flags=re.IGNORECASE)
    pitch_match = re.search(r"pitch\s*[:=]?\s*(-?[0-9]+(?:\.[0-9]+)?)", goal, flags=re.IGNORECASE)
    if left:
        yaw = float(left.group(1))
        found = True
    if right:
        yaw = -float(right.group(1))
        found = True
    if up:
        pitch = float(up.group(1))
        found = True
    if down:
        pitch = -float(down.group(1))
        found = True
    if yaw_match:
        yaw = float(yaw_match.group(1))
        found = True
    if pitch_match:
        pitch = float(pitch_match.group(1))
        found = True
    return (yaw, pitch) if found else None


def _validate_camera_angles(yaw_deg: float, pitch_deg: float) -> None:
    if yaw_deg < -90 or yaw_deg > 90:
        raise SchedulerError(
            "CAMERA_YAW_RANGE_INVALID",
            f"yaw_deg {yaw_deg:g} outside [-90, 90]",
            metadata={"upstream_error_code": "CAMERA_YAW_RANGE_INVALID", "yaw_deg": yaw_deg, "allowed_range": [-90, 90]},
        )
    if pitch_deg < -30 or pitch_deg > 30:
        raise SchedulerError(
            "CAMERA_PITCH_RANGE_INVALID",
            f"pitch_deg {pitch_deg:g} outside [-30, 30]",
            metadata={"upstream_error_code": "CAMERA_PITCH_RANGE_INVALID", "pitch_deg": pitch_deg, "allowed_range": [-30, 30]},
        )


def _extract_target(goal: str) -> str:
    match = re.search(r"工位\s*(10|[1-9])", goal)
    if match:
        return f"工位{int(match.group(1))}"
    return "workspace"


def _is_multi_angle_goal(goal: str) -> bool:
    normalized = "".join(goal.lower().split())
    return any(token in normalized for token in ("多角度", "multiangle", "multi_angle"))


def _is_stop_goal(goal: str) -> bool:
    normalized = "".join(goal.lower().split())
    return any(token in normalized for token in ("停止", "急停", "stop", "emergencystop"))


def _camera_pose_label(yaw_deg: float, pitch_deg: float) -> str:
    def part(prefix: str, value: float) -> str:
        direction = "p" if value >= 0 else "m"
        rendered = ("%g" % abs(value)).replace(".", "_")
        return f"{prefix}_{direction}{rendered}"

    return f"{part('yaw', yaw_deg)}_{part('pitch', pitch_deg)}"


def _graph_id(*, goal: str, agent_id: str, app_id: str, session_id: str, user_goal_id: str) -> str:
    from .models import stable_hash_payload

    digest = stable_hash_payload({"compiler": "deterministic", "goal": goal, "agent_id": agent_id, "app_id": app_id, "session_id": session_id, "user_goal_id": user_goal_id})
    return f"graph_{digest[:32]}"

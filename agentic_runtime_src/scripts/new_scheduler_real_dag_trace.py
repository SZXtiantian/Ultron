#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

import yaml


REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SRC = REPO_ROOT / "agentic_runtime_src"
APP_ROOT = REPO_ROOT / "agentic_apps"
if str(RUNTIME_SRC) not in sys.path:
    sys.path.insert(0, str(RUNTIME_SRC))
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from agentic_os.kernel.access import AccessDecision  # noqa: E402
from agentic_runtime.dispatcher.app_index import AppIndex, AppIndexEntry  # noqa: E402
from agentic_runtime.llm.config import load_llm_config  # noqa: E402
from agentic_runtime.server import RuntimeServer  # noqa: E402


CASES = [
    "右转2度，下压2度拍照",
    "左转91度拍照",
    "检查工位3",
    "先检查工位3，再右转2度下压2度拍一张照片",
]

REQUIRED_SERVICES = [
    "/agentic/safety/check",
    "/agentic/perception/capture_photo",
    "/agentic/robot/get_state",
    "/agentic/world/resolve_place",
    "/agentic/robot/stop",
]
REQUIRED_ACTIONS = [
    "/agentic/arm/move_camera_pose",
    "/agentic/arm/move_named",
    "/agentic/robot/navigate_to_place",
]
REQUIRED_INTERFACES = [
    "agentic_msgs/action/MoveArmCameraPose",
    "agentic_msgs/action/MoveArmNamed",
    "agentic_msgs/action/NavigateToPlace",
    "agentic_msgs/srv/CapturePhoto",
    "agentic_msgs/srv/CheckSafety",
    "agentic_msgs/srv/GetRobotState",
    "agentic_msgs/srv/InspectArea",
    "agentic_msgs/srv/ResolvePlace",
]
REQUIRED_TOPIC_PATTERNS = [
    "servo_controller",
    "ros_robot_controller",
    "depth_cam",
    "camera",
    "image_raw",
]


class RealRunInterventionProvider:
    """Explicit local operator approval for this diagnostic run.

    This provider does not skip AccessManager. It supplies the intervention
    decision that AccessManager asks for when a real LLM or robot capability is
    high risk.
    """

    def __init__(self, *, allow_llm: bool, allow_motion: bool, allow_sensor: bool) -> None:
        self.allow_llm = allow_llm
        self.allow_motion = allow_motion
        self.allow_sensor = allow_sensor

    def request_confirmation(self, request) -> AccessDecision:
        resource_type = str(request.resource.resource_type or "").lower()
        resource_id = str(request.resource.resource_id or "").lower()
        if resource_type == "llm" and resource_id == "external_provider" and self.allow_llm:
            return AccessDecision(
                allowed=True,
                reason="new scheduler real DAG diagnostic approved external LLM provider call",
                requires_intervention=True,
                intervention_id="ivn_new_scheduler_real_llm",
                metadata={"approval_source": "new_scheduler_real_dag_trace.py"},
            )
        if resource_type == "robot_motion" and self.allow_motion:
            return AccessDecision(
                allowed=True,
                reason="new scheduler real DAG diagnostic approved real robot motion",
                requires_intervention=True,
                intervention_id="ivn_new_scheduler_real_motion",
                metadata={"approval_source": "new_scheduler_real_dag_trace.py"},
            )
        if resource_type == "robot_sensor" and self.allow_sensor:
            return AccessDecision(
                allowed=True,
                reason="new scheduler real DAG diagnostic approved real robot sensor access",
                requires_intervention=True,
                intervention_id="ivn_new_scheduler_real_sensor",
                metadata={"approval_source": "new_scheduler_real_dag_trace.py"},
            )
        return AccessDecision(
            allowed=False,
            error_code="ACCESS_INTERVENTION_REQUIRED",
            reason=f"diagnostic approval not enabled for {resource_type}:{resource_id}",
            requires_intervention=True,
            intervention_id="ivn_new_scheduler_real_denied",
        )


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    run_root = Path(args.run_root).expanduser() if args.run_root else Path("/tmp") / f"agentic_new_scheduler_real_dag_{int(time.time())}"
    run_root.mkdir(parents=True, exist_ok=True)
    output_path = Path(args.output).expanduser() if args.output else run_root / "new_scheduler_real_dag_trace.json"

    report: dict[str, Any] = {
        "schema_version": "1.0",
        "created_at_unix": time.time(),
        "repo_root": str(REPO_ROOT),
        "runtime_src": str(RUNTIME_SRC),
        "app_root": str(APP_ROOT),
        "run_root": str(run_root),
        "task_file": str(REPO_ROOT / "NEW_SCHEDULER_TWO_AGENT_TEST_TASK.md"),
        "preflight": {},
        "cases": [],
        "summary": {},
    }
    report["preflight"] = run_preflight()
    cases = CASES if not args.case else [args.case]
    for index, text in enumerate(cases, start=1):
        case_dir = run_root / f"case_{index:02d}"
        case_dir.mkdir(parents=True, exist_ok=True)
        trace = run_case(
            text,
            case_dir=case_dir,
            max_ticks=args.max_ticks,
            allow_llm=not args.no_llm,
            allow_motion=args.execute_real_motion,
            allow_sensor=True,
        )
        report["cases"].append(trace)
        _write_json(output_path, report)
    report["summary"] = summarize_cases(report["cases"])
    _write_json(output_path, report)
    print(json.dumps({"success": True, "trace_path": str(output_path), "summary": report["summary"]}, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if all(item.get("case_status") == "PASS" for item in report["cases"]) else 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run real EnvironmentAwareDAGScheduler DAG traces.")
    parser.add_argument("--run-root", default="")
    parser.add_argument("--output", default="")
    parser.add_argument("--case", default="")
    parser.add_argument("--max-ticks", type=int, default=20)
    parser.add_argument("--execute-real-motion", action="store_true")
    parser.add_argument("--no-llm", action="store_true")
    return parser


def run_preflight() -> dict[str, Any]:
    app_index = AppIndex.load(APP_ROOT)
    compile_result = run_command(
        [
            "python3",
            "-m",
            "py_compile",
            *[
                str(path)
                for root in (APP_ROOT / "robot_photographer_agent", APP_ROOT / "lab_workstation_inspection_agent")
                for path in sorted(root.rglob("*.py"))
                if "__pycache__" not in path.parts
            ],
        ],
        timeout_s=60,
    )
    forbidden = run_command(
        [
            "rg",
            "-n",
            r"import rclpy|from rclpy|/cmd_vel|/scan|/odom|/tf|NavigateToPose|MoveGroup",
            str(APP_ROOT / "robot_photographer_agent"),
            str(APP_ROOT / "lab_workstation_inspection_agent"),
        ],
        timeout_s=20,
        allow_returncodes={0, 1},
    )
    services = ros_list(["ros2", "service", "list"])
    actions = ros_list(["ros2", "action", "list"])
    topics = ros_list(["ros2", "topic", "list", "-t"])
    interfaces = {name: ros_interface_show(name) for name in REQUIRED_INTERFACES}
    llm_status = llm_config_status()
    return {
        "apps": [entry.to_dict() for entry in app_index.entries],
        "required_apps_present": {
            "robot_photographer_agent": app_index.get("robot_photographer_agent") is not None,
            "lab_workstation_inspection_agent": app_index.get("lab_workstation_inspection_agent") is not None,
        },
        "py_compile": compile_result,
        "forbidden_ros_calls": forbidden,
        "ros_graph": {
            "services": services,
            "actions": actions,
            "topics": topics,
            "required_services_visible": {name: name in services.get("items", []) for name in REQUIRED_SERVICES},
            "required_actions_visible": {name: name in actions.get("items", []) for name in REQUIRED_ACTIONS},
            "required_interfaces_resolvable": {name: bool(result.get("success")) for name, result in interfaces.items()},
            "required_interfaces": interfaces,
            "required_topic_patterns_visible": {
                pattern: any(pattern in item for item in topics.get("items", [])) for pattern in REQUIRED_TOPIC_PATTERNS
            },
        },
        "llm_config": llm_status,
    }


def run_case(
    text: str,
    *,
    case_dir: Path,
    max_ticks: int,
    allow_llm: bool,
    allow_motion: bool,
    allow_sensor: bool,
) -> dict[str, Any]:
    started = time.time()
    route = route_user_text(text)
    trace: dict[str, Any] = {
        "user_input": text,
        "case_dir": str(case_dir),
        "route": route,
        "app_task_input": route.get("app_task_input", {}),
        "app_plan": app_plan_probe(route),
        "runtime_config_path": "",
        "scheduler_entry": "EnvironmentAwareDAGScheduler.submit_goal",
        "before": {},
        "agent": {},
        "submit": {},
        "after_submit": {},
        "ticks": [],
        "final": {},
        "events": [],
        "audit": {},
        "bridge_client_status": {},
        "case_status": "BLOCKED",
        "blocking_reasons": [],
        "duration_s": 0.0,
    }

    selected_app_id = str(route.get("selected_app_id") or "")
    if selected_app_id == "unsupported":
        trace["case_status"] = "BLOCKED"
        trace["blocking_reasons"].append("App routing returned unsupported")
        trace["duration_s"] = round(time.time() - started, 3)
        return trace

    old_env = dict(os.environ)
    server: RuntimeServer | None = None
    try:
        config_path = write_runtime_config(case_dir, allow_llm=allow_llm)
        trace["runtime_config_path"] = str(config_path)
        os.environ["AGENTIC_RUNTIME_CONFIG"] = str(config_path)
        os.environ["AGENTIC_VAR"] = str(case_dir / "var")
        os.environ["AGENTIC_REPORT_LOG"] = str(case_dir / "var" / "reports" / "report.jsonl")
        os.environ["AGENTIC_REAL_ROBOT_ALLOW_ARM_MOTION"] = "1" if allow_motion else "0"
        os.environ["AGENTIC_REAL_ROBOT_ALLOW_MANIPULATION"] = "1" if allow_motion else "0"
        server = RuntimeServer.create()
        service = server.kernel_service
        service.access_manager.intervention_provider = RealRunInterventionProvider(
            allow_llm=allow_llm,
            allow_motion=allow_motion,
            allow_sensor=allow_sensor,
        )
        trace["bridge_client_status"] = safe_call(lambda: server.bridge_client.status())
        scheduler = service.scheduler
        trace["before"] = scheduler.debug_snapshot() if hasattr(scheduler, "debug_snapshot") else {"error": "debug_snapshot unavailable"}
        agent = service.create_agent(
            app_id=selected_app_id,
            session_id=f"sess_new_scheduler_{safe_name(text)[:24]}",
            agent_name=selected_app_id,
            created_by="new_scheduler_real_dag_trace",
            metadata={"user_input": text, "route": route},
        )
        trace["agent"]["created"] = agent.to_dict()
        start_response = service.start_agent(agent.agent_id, reason="new_scheduler_real_dag_trace")
        trace["agent"]["start_response"] = response_mapping(start_response)
        trace["agent"]["started"] = service.get_agent(agent.agent_id)
        submit_response = scheduler.submit_goal(
            text,
            agent_id=agent.agent_id,
            app_id=selected_app_id,
            session_id=agent.session_id,
            agent_name=selected_app_id,
        )
        trace["submit"] = response_mapping(submit_response)
        trace["after_submit"] = scheduler.debug_snapshot() if hasattr(scheduler, "debug_snapshot") else {}
        graph_id = str(submit_response.get("task_graph_id", "") if hasattr(submit_response, "get") else "")
        if not graph_id and submit_response.success and isinstance(submit_response.data, dict):
            graph_id = str(submit_response.data.get("task_graph_id") or "")
        trace["task_graph_id"] = graph_id

        if submit_response.success:
            for tick_index in range(1, max_ticks + 1):
                tick_before = scheduler.debug_snapshot()
                decisions = scheduler.tick(max_dispatch=1)
                tick_after = scheduler.debug_snapshot()
                trace["ticks"].append(
                    {
                        "tick": tick_index,
                        "before": compact_snapshot(tick_before, graph_id),
                        "decisions": decisions,
                        "after": compact_snapshot(tick_after, graph_id),
                        "agent_after": safe_call(lambda: service.get_agent(agent.agent_id)),
                    }
                )
                if graph_id and graph_terminal(tick_after, graph_id):
                    break
                if not decisions and not tick_after.get("ready_queue") and not tick_after.get("running_nodes"):
                    break
        trace["final"] = scheduler.debug_snapshot() if hasattr(scheduler, "debug_snapshot") else {}
        trace["events"] = service.event_sink.recent(limit=500)
        trace["audit"] = {
            "audit_log_path": str(server.config.audit_log_path),
            "recent": safe_call(lambda: server.audit_logger.recent(limit=200)),
            "recent_syscalls": safe_call(lambda: service.recent_syscalls(limit=200)),
            "agent_resources": safe_call(lambda: service.kernel_status().get("agent_resources", {})),
        }
        trace["case_status"], trace["blocking_reasons"] = classify_case(trace)
    except Exception as exc:
        trace["case_status"] = "BLOCKED"
        trace["blocking_reasons"].append(f"{type(exc).__name__}: {exc}")
    finally:
        if server is not None:
            safe_call(server.shutdown)
        os.environ.clear()
        os.environ.update(old_env)
        trace["duration_s"] = round(time.time() - started, 3)
        _write_json(case_dir / "trace.json", trace)
    return trace


def write_runtime_config(case_dir: Path, *, allow_llm: bool) -> Path:
    llm = load_llm_config().require_ready() if allow_llm else None
    if llm is not None:
        os.environ["AGENTIC_NEW_SCHEDULER_LLM_API_KEY"] = llm.api_key
    var_root = case_dir / "var"
    payload: dict[str, Any] = {
        "runtime": {
            "audit_log_path": str(var_root / "audit" / "audit.jsonl"),
            "memory_db_path": str(var_root / "memory" / "memory.sqlite3"),
            "default_skill_timeout_s": 60,
            "app_root": str(APP_ROOT),
            "skill_provider_root": str(RUNTIME_SRC / "system_skills"),
            "skill_provider_transport": "cli",
            "ros_bridge_mode": "cli",
            "daemon_host": "127.0.0.1",
            "daemon_port": 8765,
            "session_root": str(var_root / "sessions"),
            "storage_root": str(var_root / "storage"),
            "context_root": str(var_root / "context"),
            "scheduler_policy": "single_robot_fifo",
            "memory_provider": "sqlite",
            "tool_root": str(var_root / "tools"),
            "bridge_root": "/opt/agentic/bridges/ros2",
            "bridge_profile_root": "/opt/agentic/etc/bridge_profiles",
            "robot_profile_root": "/opt/agentic/etc/robot_profiles",
            "enable_daemon_api": True,
        },
        "kernel": {
            "scheduler_policy": "env_aware_priority_dag",
            "llm": {
                "routing_strategy": "sequential",
                "configs": [],
            },
            "memory": {"provider": "sqlite", "max_notes": 1000},
            "tool": {"tool_root": str(var_root / "tools"), "mcp_enabled": False},
        },
    }
    if llm is not None:
        payload["kernel"]["llm"]["configs"].append(
            {
                "name": "real-new-scheduler-llm",
                "backend": "openai_compatible",
                "base_url": llm.base_url,
                "api_key_env": "AGENTIC_NEW_SCHEDULER_LLM_API_KEY",
                "model": llm.model,
                "enabled": True,
                "capabilities": ["chat", "json", "scheduler_planning"],
                "supports_json": True,
                "timeout_s": llm.timeout_s,
            }
        )
    config_path = case_dir / "runtime.new_scheduler_real.yaml"
    config_path.write_text(yaml.safe_dump(payload, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return config_path


def route_user_text(text: str) -> dict[str, Any]:
    app_index = AppIndex.load(APP_ROOT)
    candidates = []
    compact = re.sub(r"\s+", "", text.lower())
    for entry in app_index.enabled_entries():
        matched = []
        for keyword in [*entry.keywords_zh, *entry.keywords_en]:
            if keyword and keyword.lower().replace(" ", "") in compact:
                matched.append(keyword)
        intent_matches = [intent for intent in entry.intents if intent.lower().replace("_", "") in compact]
        score = len(set(matched)) * 100 + len(intent_matches) * 50 + entry.dispatch_priority
        candidates.append(
            {
                "app_id": entry.app_id,
                "dispatch_priority": entry.dispatch_priority,
                "intents": entry.intents,
                "keywords_zh": entry.keywords_zh,
                "risk_classes": entry.risk_classes,
                "matched_keywords": sorted(set(matched)),
                "intent_matches": intent_matches,
                "score": score,
            }
        )
    positive = [item for item in candidates if item["matched_keywords"] or item["intent_matches"]]
    selected = max(positive or candidates, key=lambda item: (item["score"], item["dispatch_priority"], item["app_id"])) if candidates else None
    if selected is None or selected["score"] <= 0:
        selected_app_id = "unsupported"
    else:
        selected_app_id = str(selected["app_id"])
    composite = is_composite_request(text, positive)
    if composite and any(item["app_id"] == "lab_workstation_inspection_agent" for item in positive):
        selected_app_id = "lab_workstation_inspection_agent"
    return {
        "planner": "diagnostic_app_index_keyword_score",
        "selected_app_id": selected_app_id,
        "selected_app_note": "composite request forced to primary lab app because scheduler submit_goal accepts one app_id"
        if composite
        else "",
        "composite_request": composite,
        "candidate_apps": sorted(candidates, key=lambda item: (-item["score"], item["app_id"])),
        "route_reason": route_reason(selected_app_id, positive, composite),
        "app_task_input": app_task_input(selected_app_id, text),
    }


def route_reason(selected_app_id: str, positive: list[dict[str, Any]], composite: bool) -> str:
    if selected_app_id == "unsupported":
        return "no enabled AppIndex candidate matched"
    matched = next((item for item in positive if item["app_id"] == selected_app_id), None)
    reason = f"AppIndex keyword score selected {selected_app_id}"
    if matched:
        reason += f"; matched_keywords={matched['matched_keywords']}"
    if composite:
        reason += "; composite request also matched another app, but submit_goal is single app scoped"
    return reason


def is_composite_request(text: str, positive: list[dict[str, Any]]) -> bool:
    app_ids = {str(item["app_id"]) for item in positive}
    sequenced = any(token in text for token in ("先", "再", "然后", "之后"))
    return sequenced and {"robot_photographer_agent", "lab_workstation_inspection_agent"} <= app_ids


def app_task_input(app_id: str, text: str) -> dict[str, Any]:
    base = {"text": text, "allow_arm_motion": True, "assume_yes": True}
    if app_id == "lab_workstation_inspection_agent":
        target_match = re.search(r"工位\s*(10|[1-9])", text)
        target = f"工位{int(target_match.group(1))}" if target_match else text
        return {
            "targets": target,
            "user_instruction": text,
            "inspection_mode": "multi_angle_photo",
            "require_photo_llm": True,
            **base,
        }
    return base


def app_plan_probe(route: dict[str, Any]) -> dict[str, Any]:
    app_id = str(route.get("selected_app_id") or "")
    task_input = dict(route.get("app_task_input") or {})
    if app_id == "robot_photographer_agent":
        try:
            from robot_photographer_agent.planner import plan_task
            from robot_photographer_agent.validation import validate_plan

            plan = plan_task(task_input)
            validated = validate_plan(
                plan,
                allow_arm_motion=bool(task_input.get("allow_arm_motion", False)),
                assume_yes=bool(task_input.get("assume_yes", False)),
            )
            return {"available": True, "success": True, "plan": validated}
        except Exception as exc:
            return {"available": True, "success": False, "error": f"{type(exc).__name__}: {exc}"}
    if app_id == "lab_workstation_inspection_agent":
        return {
            "available": True,
            "success": True,
            "plan_source": "lab_workstation_inspection_agent app skill generates route at runtime",
            "task_input": task_input,
        }
    return {"available": False, "success": False, "error": "no selected app planner probe"}


def classify_case(trace: dict[str, Any]) -> tuple[str, list[str]]:
    reasons: list[str] = []
    submit = dict(trace.get("submit") or {})
    if not submit.get("success"):
        error_code = str(submit.get("error_code") or "")
        if expected_structured_rejection(trace, error_code):
            return "PASS", [f"expected structured rejection: {error_code}"]
        if error_code == "SCHEDULER_MULTI_APP_DAG_UNSUPPORTED":
            return "BLOCKED", [f"structured unsupported multi-app DAG: {error_code}"]
        reasons.append(f"submit_goal failed: {error_code}")
        return "BLOCKED" if blocked_error(error_code) else "FAIL", reasons
    final = dict(trace.get("final") or {})
    graph_id = str(trace.get("task_graph_id") or "")
    graph = dict((final.get("graphs") or {}).get(graph_id) or {})
    nodes = dict(graph.get("nodes") or {})
    if trace.get("route", {}).get("composite_request"):
        app_ids = {str(node.get("app_id") or "") for node in nodes.values()}
        agent_ids = {str(node.get("agent_id") or "") for node in nodes.values()}
        if len(app_ids) < 2 or len(agent_ids) < 2:
            reasons.append("composite request did not produce a two-App/two-ACB DAG")
            return "BLOCKED", reasons
    failed_nodes = [node for node in nodes.values() if str(node.get("status")) in {"failed", "blocked", "stale", "rejected"}]
    if failed_nodes:
        codes = sorted({str(node.get("error_code") or "") for node in failed_nodes if str(node.get("error_code") or "")})
        reasons.append(f"terminal failed/blocked nodes: {codes}")
        return ("BLOCKED" if any(blocked_error(code) for code in codes) else "FAIL"), reasons
    if graph.get("status") == "completed":
        bridge_evidence = extract_bridge_evidence(trace)
        if bridge_evidence:
            return "PASS", reasons
        reasons.append("graph completed without ROS bridge/hardware evidence")
        return "FAIL", reasons
    reasons.append(f"graph did not reach completed status: {graph.get('status')}")
    return "BLOCKED", reasons


def blocked_error(error_code: str) -> bool:
    markers = (
        "UNAVAILABLE",
        "UNCONFIGURED",
        "REQUIRED",
        "TIMEOUT",
        "ACCESS_INTERVENTION",
        "SKILL_NOT_FOUND",
        "CAPABILITY_UNAVAILABLE",
        "BACKEND_UNAVAILABLE",
        "UNSUPPORTED",
        "ROS_",
        "SCHEDULER_LLM_REAL_PROVIDER_REQUIRED",
    )
    return any(marker in error_code for marker in markers)


def expected_structured_rejection(trace: dict[str, Any], error_code: str) -> bool:
    text = str(trace.get("user_input") or "")
    if "91" in text and "拍" in text and error_code in {"CAMERA_YAW_RANGE_INVALID", "SCHEDULER_GOAL_COVERAGE_INVALID"}:
        return True
    return False


def graph_terminal(snapshot: dict[str, Any], graph_id: str) -> bool:
    graph = dict((snapshot.get("graphs") or {}).get(graph_id) or {})
    return str(graph.get("status") or "") in {"completed", "failed", "cancelled"}


def compact_snapshot(snapshot: dict[str, Any], graph_id: str = "") -> dict[str, Any]:
    graph = dict((snapshot.get("graphs") or {}).get(graph_id) or {}) if graph_id else {}
    return {
        "revision": snapshot.get("global_revision"),
        "nodes_by_status": snapshot.get("nodes_by_status"),
        "ready_queue": snapshot.get("ready_queue"),
        "running_nodes": snapshot.get("running_nodes"),
        "blocked_nodes": snapshot.get("blocked_nodes"),
        "completed_nodes": snapshot.get("completed_nodes"),
        "failed_nodes": snapshot.get("failed_nodes"),
        "leases": snapshot.get("leases"),
        "graph": compact_graph(graph),
    }


def compact_graph(graph: dict[str, Any]) -> dict[str, Any]:
    if not graph:
        return {}
    return {
        "task_graph_id": graph.get("task_graph_id"),
        "status": graph.get("status"),
        "root_goal": graph.get("root_goal"),
        "planner_call_syscall_id": graph.get("planner_call_syscall_id"),
        "planner_model": graph.get("planner_model"),
        "nodes": [
            {
                "node_id": node.get("node_id"),
                "capability": node.get("capability"),
                "query_type": node.get("query_type"),
                "operation_type": node.get("operation_type"),
                "status": node.get("status"),
                "lane": node.get("lane"),
                "resources": node.get("resources"),
                "required_permissions": node.get("required_permissions"),
                "syscall_id": node.get("syscall_id"),
                "resource_lease_ids": node.get("resource_lease_ids"),
                "error_code": node.get("error_code"),
            }
            for node in dict(graph.get("nodes") or {}).values()
        ],
        "edges": graph.get("edges"),
    }


def extract_bridge_evidence(trace: dict[str, Any]) -> list[dict[str, Any]]:
    evidence = []
    for record in trace.get("audit", {}).get("recent", []) or []:
        if not isinstance(record, dict):
            continue
        backend = str(record.get("backend") or "")
        skill = str(record.get("skill_name") or "")
        if backend in {"ros2_service", "ros2_action"} or skill.startswith(("robot.", "arm.", "perception.", "world.")):
            evidence.append(record)
    return evidence


def summarize_cases(cases: list[dict[str, Any]]) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for case in cases:
        status = str(case.get("case_status") or "UNKNOWN")
        counts[status] = counts.get(status, 0) + 1
    return {"counts": counts, "total": len(cases)}


def llm_config_status() -> dict[str, Any]:
    try:
        cfg = load_llm_config().require_ready()
        return {
            "ready": True,
            "provider": cfg.provider,
            "base_url": cfg.base_url,
            "model": cfg.model,
            "api_key": f"<set length={len(cfg.api_key)}>",
        }
    except Exception as exc:
        return {"ready": False, "error": f"{type(exc).__name__}: {exc}"}


def ros_list(command: list[str]) -> dict[str, Any]:
    result = run_command(command, timeout_s=10, allow_returncodes={0})
    items = [line.strip().split(" ", 1)[0] for line in result.get("stdout", "").splitlines() if line.strip()]
    return {**result, "items": items}


def ros_interface_show(interface_name: str) -> dict[str, Any]:
    return run_command(["ros2", "interface", "show", interface_name], timeout_s=10, allow_returncodes={0})


def run_command(command: list[str], *, timeout_s: int, allow_returncodes: set[int] | None = None) -> dict[str, Any]:
    allow_returncodes = {0} if allow_returncodes is None else set(allow_returncodes)
    try:
        completed = subprocess.run(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout_s, check=False)
        return {
            "command": command,
            "returncode": completed.returncode,
            "success": completed.returncode in allow_returncodes,
            "stdout": completed.stdout,
            "stderr": completed.stderr,
        }
    except Exception as exc:
        return {"command": command, "returncode": -1, "success": False, "stdout": "", "stderr": f"{type(exc).__name__}: {exc}"}


def safe_call(fn) -> Any:
    try:
        return fn()
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


def response_mapping(response: Any) -> dict[str, Any]:
    if hasattr(response, "as_mapping"):
        return dict(response.as_mapping())
    if hasattr(response, "to_dict"):
        return dict(response.to_dict())
    if hasattr(response, "__dict__"):
        try:
            return asdict(response)
        except Exception:
            return dict(response.__dict__)
    if isinstance(response, dict):
        return dict(response)
    return {"value": response}


def safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_") or "case"


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, default=str), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())

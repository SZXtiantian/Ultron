from __future__ import annotations

import pytest

from agentic_os.kernel.hooks import KernelQueueStore
from agentic_os.kernel.scheduler import EnvironmentAwareDAGScheduler, QueryType, SchedulerError, TaskGraphPlanner
from agentic_os.kernel.scheduler.admission import AdmissionController
from agentic_os.kernel.system_call import KernelResponse
from agentic_os.kernel.system_call.executor import SyscallExecutionResult
from agentic_os.kernel.system_call.models import KernelSyscall
from agentic_runtime.kernel_service import KernelService


class ReportOnlyPlannerKernelService:
    def __init__(self) -> None:
        self.calls = []

    def execute_request(self, agent_name, query, timeout_s=None):
        self.calls.append((agent_name, query, timeout_s))
        syscall = KernelSyscall.create(agent_name, "llm", query.operation_type, query.params)
        syscall.syscall_id = "ksc_report_only_planner"
        syscall.target = "llm"
        payload = _report_only_payload()
        response = KernelResponse.ok(payload, metadata={"audit_id": "audit_report_only_planner", "model": "test-model"}, data=payload)
        return SyscallExecutionResult(
            syscall=syscall,
            response=response,
            success=True,
            metadata={"queue_name": "llm", "audit_id": "audit_report_only_planner", "model": "test-model"},
        )


class FailIfCalledKernelService:
    def __init__(self) -> None:
        self.calls = []

    def execute_request(self, agent_name, query, timeout_s=None):
        self.calls.append((agent_name, query, timeout_s))
        raise AssertionError("deterministic scheduler compiler should not call kernel_service")


def test_report_only_robot_goal_is_rejected_with_stable_coverage_error():
    service = ReportOnlyPlannerKernelService()
    planner = TaskGraphPlanner(kernel_service=service, admission=AdmissionController())

    with pytest.raises(SchedulerError) as error:
        planner.generate_task_graph(
            "右转2度拍照",
            agent_id="agent",
            app_id="generic_robot_app",
            session_id="sess",
            user_goal_id="goal_expected",
        )

    assert error.value.error_code == "SCHEDULER_GOAL_COVERAGE_INVALID"
    assert error.value.metadata["missing_capabilities"] == ["arm.move_camera_pose", "perception.capture_photo"]
    assert service.calls[0][1].operation_type == "scheduler_generate_task_graph"


def test_robot_photographer_parametric_capture_compiles_arm_photo_home_dag():
    service = FailIfCalledKernelService()
    planner = TaskGraphPlanner(kernel_service=service, admission=AdmissionController())

    graph = planner.generate_task_graph(
        "右转2度，下压2度拍照",
        agent_id="agent",
        app_id="robot_photographer_agent",
        session_id="sess",
        user_goal_id="goal_expected",
    )

    assert service.calls == []
    assert list(graph.nodes) == ["arm_move_camera_pose", "capture_photo", "arm_home", "report"]
    assert [node.capability for node in graph.nodes.values()] == [
        "arm.move_camera_pose",
        "perception.capture_photo",
        "arm.move_named",
        "report.say",
    ]
    assert [(edge.source_id, edge.target_id) for edge in graph.edges] == [
        ("arm_move_camera_pose", "capture_photo"),
        ("capture_photo", "arm_home"),
        ("arm_home", "report"),
    ]
    arm_node = graph.nodes["arm_move_camera_pose"]
    assert arm_node.query_type == QueryType.ROBOT_CAPABILITY
    assert arm_node.params == {"yaw_deg": -2.0, "pitch_deg": -2.0, "timeout_s": 8}
    assert arm_node.required_permissions == ["arm.move.camera_pose"]
    assert [request.resource_id for request in arm_node.resources] == ["arm"]
    assert arm_node.safety_constraints["yaw_deg_range"] == [-90, 90]
    capture_node = graph.nodes["capture_photo"]
    assert capture_node.required_permissions == ["perception.capture"]
    assert [request.resource_id for request in capture_node.resources] == ["camera"]


def test_robot_photographer_yaw_out_of_range_rejected_before_admission_or_dispatch():
    service = FailIfCalledKernelService()
    scheduler = EnvironmentAwareDAGScheduler(KernelQueueStore(), {}, kernel_service=service)

    response = scheduler.submit_goal(
        "左转91度拍照",
        agent_id="agent",
        app_id="robot_photographer_agent",
        session_id="sess",
        agent_name="robot_photographer_agent",
    )

    assert response.success is False
    assert response.error_code == "CAMERA_YAW_RANGE_INVALID"
    assert response.metadata["upstream_error_code"] == "CAMERA_YAW_RANGE_INVALID"
    assert scheduler.graph_store.global_dag.graphs == {}
    assert scheduler.ready_queue.snapshot() == []
    assert service.calls == []


def test_lab_workstation_inspection_compiles_state_resolve_navigate_inspect_dag():
    service = FailIfCalledKernelService()
    planner = TaskGraphPlanner(kernel_service=service, admission=AdmissionController())

    graph = planner.generate_task_graph(
        "检查工位3",
        agent_id="agent",
        app_id="lab_workstation_inspection_agent",
        session_id="sess",
        user_goal_id="goal_expected",
    )

    assert service.calls == []
    assert [node.capability for node in graph.nodes.values()] == [
        "robot.get_state",
        "world.resolve_place",
        "robot.navigate_to",
        "robot.inspect_area",
        "report.say",
    ]
    assert [(edge.source_id, edge.target_id) for edge in graph.edges] == [
        ("robot_get_state", "world_resolve_place"),
        ("world_resolve_place", "robot_navigate_to"),
        ("robot_navigate_to", "robot_inspect_area"),
        ("robot_inspect_area", "report"),
    ]
    assert graph.nodes["world_resolve_place"].params == {"name": "工位3"}
    assert graph.nodes["robot_navigate_to"].params["place"] == "工位3"
    assert [request.resource_id for request in graph.nodes["robot_navigate_to"].resources] == ["base"]
    assert [request.resource_id for request in graph.nodes["robot_inspect_area"].resources] == ["camera"]
    assert graph.nodes["robot_inspect_area"].required_permissions == ["perception.inspect", "perception.capture", "robot.move"]


def test_plain_report_goal_still_accepts_report_only_planner_graph():
    service = ReportOnlyPlannerKernelService()
    planner = TaskGraphPlanner(kernel_service=service, admission=AdmissionController())

    graph = planner.generate_task_graph(
        "create a safe report graph",
        agent_id="agent",
        app_id="generic_report_app",
        session_id="sess",
        user_goal_id="goal_expected",
    )

    assert list(graph.nodes) == ["report"]
    assert graph.nodes["report"].capability == "report.say"
    assert graph.edges == []
    assert service.calls[0][1].operation_type == "scheduler_generate_task_graph"


def test_multi_app_robot_goal_returns_structured_unsupported_error():
    service = FailIfCalledKernelService()
    scheduler = EnvironmentAwareDAGScheduler(KernelQueueStore(), {}, kernel_service=service)

    response = scheduler.submit_goal(
        "先检查工位3，再右转2度下压2度拍一张照片",
        agent_id="agent",
        app_id="lab_workstation_inspection_agent",
        session_id="sess",
        agent_name="lab_workstation_inspection_agent",
    )

    assert response.success is False
    assert response.error_code == "SCHEDULER_MULTI_APP_DAG_UNSUPPORTED"
    assert response.metadata["upstream_error_code"] == "SCHEDULER_MULTI_APP_DAG_UNSUPPORTED"
    assert scheduler.graph_store.global_dag.graphs == {}


def test_multi_app_robot_goal_compiles_global_envelope_with_secondary_acb():
    class Config:
        scheduler_policy = "fifo"
        storage_root = "/tmp/agentic_scheduler_multi_app"
        kernel = {"scheduler_policy": "env_aware_priority_dag"}

    service = KernelService(config=Config())
    primary = service.create_agent(
        app_id="lab_workstation_inspection_agent",
        session_id="sess_multi_app",
        agent_id="agent_lab_primary",
    )
    service.start_agent(primary.agent_id)

    response = service.scheduler.submit_goal(
        "先检查工位3，再右转2度下压2度拍一张照片",
        agent_id=primary.agent_id,
        app_id="lab_workstation_inspection_agent",
        session_id=primary.session_id,
        agent_name="lab_workstation_inspection_agent",
    )

    assert response.success is True
    graph = service.scheduler.graph_store.get_graph(response.data["task_graph_id"])
    assert graph.planner_model == "deterministic_scheduler_global_envelope_compiler"
    assert [(edge.source_id, edge.target_id) for edge in graph.edges] == [
        ("robot_get_state", "world_resolve_place"),
        ("world_resolve_place", "robot_navigate_to"),
        ("robot_navigate_to", "robot_inspect_area"),
        ("robot_inspect_area", "arm_move_camera_pose"),
        ("arm_move_camera_pose", "capture_photo"),
        ("capture_photo", "arm_home"),
        ("arm_home", "report"),
    ]
    photo_nodes = [node for node in graph.nodes.values() if node.app_id == "robot_photographer_agent"]
    assert [node.node_id for node in photo_nodes] == ["arm_move_camera_pose", "capture_photo", "arm_home"]
    assert all(node.agent_id != primary.agent_id for node in photo_nodes)
    assert graph.nodes["robot_inspect_area"].required_permissions == ["perception.inspect", "perception.capture", "robot.move"]
    assert graph.nodes["arm_move_camera_pose"].params == {"yaw_deg": -2.0, "pitch_deg": -2.0, "timeout_s": 8}
    agents = service.list_agents()
    photo_agent = next(agent for agent in agents if agent["app_id"] == "robot_photographer_agent")
    assert photo_agent["parent_agent_id"] == primary.agent_id
    assert photo_agent["status"] == "ready"
    service.stop()


def _report_only_payload() -> dict:
    return {
        "task_graph_id": "g_report_only",
        "user_goal_id": "goal_expected",
        "agent_id": "agent",
        "app_id": "generic_report_app",
        "session_id": "sess",
        "root_goal": "create a safe report graph",
        "nodes": {
            "report": {
                "node_id": "report",
                "task_graph_id": "g_report_only",
                "user_goal_id": "goal_expected",
                "agent_id": "agent",
                "agent_name": "generic_report_app",
                "app_id": "generic_report_app",
                "session_id": "sess",
                "capability": "report.say",
                "operation_type": "skill_call",
                "query_type": QueryType.SKILL,
                "status": "created",
                "params": {"message": "done"},
                "metadata": {},
                "dependencies": [],
                "dependents": [],
                "resources": [],
                "preconditions": [],
                "required_permissions": [],
                "safety_constraints": {},
                "produces_facts": [],
                "consumes_facts": [],
                "resource_lease_ids": [],
                "audit_ids": [],
            }
        },
        "edges": [],
        "status": "created",
    }

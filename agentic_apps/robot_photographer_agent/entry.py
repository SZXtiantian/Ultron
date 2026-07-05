from __future__ import annotations

import asyncio
import importlib.util
import inspect
import sys
from pathlib import Path
from typing import Any

from agentic_runtime.server import RuntimeServer

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))


def _load_local_module(module_name: str):
    qualified_name = f"_robot_photographer_agent_{module_name}"
    if qualified_name in sys.modules:
        return sys.modules[qualified_name]
    module_path = APP_DIR / f"{module_name}.py"
    spec = importlib.util.spec_from_file_location(qualified_name, module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load local module: {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[qualified_name] = module
    spec.loader.exec_module(module)
    return module


_planner = _load_local_module("planner")
_validation = _load_local_module("validation")
plan_task = _planner.plan_task
PhotoPlanValidationError = _validation.PhotoPlanValidationError
validate_plan = _validation.validate_plan


class RobotPhotographerAgent:
    def __init__(self, agent_name: str = "robot_photographer_agent", runtime: RuntimeServer | None = None, mock: bool = True) -> None:
        self.agent_name = agent_name
        self.runtime = runtime
        self.mock = mock

    def run(self, task_input: Any) -> dict[str, Any]:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.arun(task_input))
        raise RuntimeError("RobotPhotographerAgent.run cannot be called from an active event loop; use arun instead")

    async def arun(self, task_input: Any) -> dict[str, Any]:
        task = _normalize_task(task_input)
        runtime = self.runtime or _create_runtime(mock=bool(task.get("mock", self.mock)))
        try:
            plan = plan_task(task, llm_chat=getattr(runtime, "llm_chat", None))
        except Exception as exc:
            return {
                "schema_version": "1.0",
                "success": False,
                "plan_id": "",
                "planner_mode": "",
                "steps": [],
                "error_code": "ROBOT_PHOTOGRAPHER_LLM_REQUIRED_FAILED",
                "reason": f"required LLM photo planning failed: {exc.__class__.__name__}: {str(exc)[:160]}",
            }
        try:
            validated = validate_plan(
                plan,
                allow_arm_motion=bool(task.get("allow_arm_motion", False)),
                assume_yes=bool(task.get("assume_yes", False)),
            )
        except PhotoPlanValidationError as exc:
            return {
                "schema_version": "1.0",
                "success": False,
                "plan_id": str(plan.get("plan_id", "")),
                "planner_mode": str(plan.get("planner_mode", "")),
                "steps": [],
                "error_code": exc.code,
                "reason": exc.reason,
                "plan": plan,
            }

        run_app_kwargs: dict[str, Any] = {"plan": validated, "task_input": task}
        if "mock" in inspect.signature(runtime.scheduler.run_app).parameters:
            run_app_kwargs["mock"] = bool(task.get("mock", self.mock))
        return await runtime.scheduler.run_app("robot_photographer_agent", **run_app_kwargs)


def _normalize_task(task_input: Any) -> dict[str, Any]:
    if isinstance(task_input, dict):
        data = dict(task_input)
        if "text" not in data and "task" in data:
            data["text"] = data["task"]
        return data
    return {"text": str(task_input)}


def _create_runtime(*, mock: bool) -> RuntimeServer:
    try:
        return RuntimeServer.create(mock=mock)
    except TypeError:
        return RuntimeServer.create()

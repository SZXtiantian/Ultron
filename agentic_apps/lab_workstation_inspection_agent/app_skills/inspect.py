from __future__ import annotations

import asyncio
from functools import lru_cache
from typing import Any

from agentic_runtime.errors import AgenticRuntimeError
from robot_photographer_agent.main import execute_plan as execute_photo_plan
from robot_photographer_agent.planner import plan_task as plan_photo_task
from robot_photographer_agent.validation import PhotoPlanValidationError, validate_plan as validate_photo_plan

from lab_workstation_inspection_agent.errors import (
    FORBIDDEN_ZONE,
    HUMAN_CANCELLED,
    INSPECTION_FAILED,
    LLM_ROUTE_ORDER_INVALID,
    LLM_ROUTE_PLANNING_FAILED,
    NAVIGATION_FAILED,
    PLACE_NOT_FOUND,
    ROBOT_NOT_LOCALIZED,
    ROBOT_NOT_READY,
    ROUTE_PLANNING_FAILED,
    SAFETY_REJECTED,
    UNEXPECTED_ERROR,
)
from lab_workstation_inspection_agent.grid_planner import OccupancyGridPlanner
from lab_workstation_inspection_agent.llm_route_planner import fallback_metadata, plan_llm_route_order, plan_llm_target_order
from lab_workstation_inspection_agent.models import PlaceTarget, Pose2D, RoutePlan, RouteStep
from lab_workstation_inspection_agent.report import final_report, route_summary
from lab_workstation_inspection_agent.route import (
    RouteError,
    parse_targets,
    place_target_from_ref,
    plan_global_route,
    pose_from_mapping,
    validate_speed_profile,
    validate_targets,
)


CRITICAL_ANOMALIES = {
    "SPILL_DETECTED",
    "SMOKE_DETECTED",
    "FIRE_ALARM",
    "PATH_BLOCKED_CRITICAL",
    "PERSON_IN_RESTRICTED_ZONE",
}

INSPECTION_MODE_INSPECT_AREA = "inspect_area"
INSPECTION_MODE_MULTI_ANGLE_PHOTO = "multi_angle_photo"
PHOTO_INSPECTION_POSES = [
    "camera_center",
    "camera_yaw_left_15",
    "camera_yaw_right_15",
    "camera_pitch_up_15",
]
PHOTO_INSPECTION_LABELS = {
    "camera_center": "center",
    "camera_yaw_left_15": "yaw_left_15",
    "camera_yaw_right_15": "yaw_right_15",
    "camera_pitch_up_15": "pitch_up_15",
}


async def run(
    ctx,
    *,
    targets: str | list[str] | None = "all",
    return_to: str | None = "门口",
    route_mode: str = "llm_semantic",
    cost_model: str = "occupancy_grid_astar",
    speed_profile: str = "workstation_slow",
    max_replans: int = 2,
    user_instruction: str | None = None,
    llm_fallback_route_mode: str = "global_shortest",
    inspection_mode: str = INSPECTION_MODE_MULTI_ANGLE_PHOTO,
    allow_arm_motion: bool = False,
    assume_yes: bool = False,
    require_photo_llm: bool = True,
    dry_run: bool = False,
) -> dict[str, Any]:
    try:
        if inspection_mode not in {INSPECTION_MODE_INSPECT_AREA, INSPECTION_MODE_MULTI_ANGLE_PHOTO}:
            raise RouteError(ROUTE_PLANNING_FAILED, f"unsupported inspection_mode: {inspection_mode}")
        speed_limits = validate_speed_profile(speed_profile)
        target_names, instruction, initial_llm_metadata = await _resolve_initial_target_order(
            ctx,
            targets=targets,
            route_mode=route_mode,
            user_instruction=user_instruction,
            llm_fallback_route_mode=llm_fallback_route_mode,
        )
        await ctx.report.say(f"准备巡检 {len(target_names)} 个工位。")

        state = await ctx.robot.get_state()
        start_pose = _validated_robot_pose(state)
        places_by_name = await _resolve_targets(ctx, target_names)
        return_target = await _resolve_return_target(ctx, return_to)
        cost_lookup = _route_cost_lookup(cost_model)
        route_plan = await _plan_route(
            ctx,
            start_pose=start_pose,
            targets=[places_by_name[name] for name in target_names],
            return_to=return_target,
            route_mode=route_mode,
            cost_model=cost_model,
            cost_lookup=cost_lookup,
            user_instruction=instruction,
            llm_fallback_route_mode=llm_fallback_route_mode,
            target_order_metadata=initial_llm_metadata,
        )
        await ctx.memory.remember(
            "lab_workstation:last_route_plan",
            {
                **route_plan.to_dict(),
                "speed_profile": speed_profile,
                "speed_limits": speed_limits,
                "inspection_mode": inspection_mode,
            },
        )
        await ctx.report.say(route_summary(route_plan))

        if dry_run:
            planned_inspections = await _dry_run_inspections(
                ctx,
                route_plan,
                inspection_mode=inspection_mode,
                require_photo_llm=require_photo_llm,
            )
            report = {
                "success": True,
                "status": "dry_run",
                "error_code": "",
                "summary": f"已规划巡检路线和 {len(planned_inspections)} 个到站检查动作，未执行物理动作。",
                "route": route_plan.route,
                "route_plan": route_plan.to_dict(),
                "planned_inspections": planned_inspections,
                "results": [],
                "replan_events": [],
            }
            await ctx.memory.remember("lab_workstation:last_report", report)
            await ctx.report.say(report["summary"])
            return report

        results: list[dict[str, Any]] = []
        replan_events: list[dict[str, Any]] = []
        completed: set[str] = set()
        skipped: set[str] = set()
        queue = list(route_plan.steps)
        replan_count = 0

        while queue:
            step = queue.pop(0)
            if step.place_name in completed or step.place_name in skipped:
                continue
            if step.inspect:
                remaining_targets = [
                    places_by_name[item.place_name]
                    for item in queue
                    if item.inspect and item.place_name not in completed and item.place_name not in skipped
                ]
                current_target = places_by_name[step.place_name]
                nav_result = await _navigate_with_replan(
                    ctx,
                    step,
                    current_target,
                    remaining_targets,
                    return_target,
                    route_mode,
                    cost_model,
                    cost_lookup,
                    instruction,
                    llm_fallback_route_mode,
                    replan_count,
                    max_replans,
                    replan_events,
                )
                if nav_result["action"] == "replanned":
                    replan_count += 1
                    queue = nav_result["steps"]
                    continue
                if nav_result["action"] == "skipped":
                    skipped.add(step.place_name)
                    results.append(_step_result(step.place_name, "skipped", error_code=NAVIGATION_FAILED, reason=nav_result["reason"]))
                    continue
                if nav_result["action"] == "cancelled":
                    await ctx.robot.stop(reason="navigation_failed_cancelled")
                    report = final_report(route_plan, results, replan_events)
                    report.update({"success": False, "error_code": HUMAN_CANCELLED, "reason": nav_result["reason"]})
                    await ctx.memory.remember("lab_workstation:last_report", report)
                    await ctx.report.say("巡检任务已取消。")
                    return report

                inspection = await _inspect_step(
                    ctx,
                    step,
                    inspection_mode=inspection_mode,
                    allow_arm_motion=allow_arm_motion,
                    assume_yes=assume_yes,
                    require_photo_llm=require_photo_llm,
                )
                results.append(inspection)
                completed.add(step.place_name)
                await ctx.memory.remember(f"lab_workstation:{step.place_name}:last_result", inspection)
                if _has_critical_anomaly(inspection):
                    await ctx.robot.stop(reason="critical_inspection_anomaly")
                    report = final_report(route_plan, results, replan_events)
                    report.update(
                        {
                            "success": False,
                            "error_code": SAFETY_REJECTED,
                            "reason": f"critical anomaly at {step.place_name}",
                        }
                    )
                    await ctx.memory.remember("lab_workstation:last_report", report)
                    await ctx.report.say(f"{step.place_name} 发现严重异常，机器人已停止。")
                    return report
            else:
                try:
                    await ctx.report.say(f"正在返回{step.place_name}。")
                    await ctx.robot.navigate_to(step.place_name, timeout_s=120)
                    results.append(_step_result(step.place_name, "returned"))
                except AgenticRuntimeError as exc:
                    results.append(_step_result(step.place_name, "failed", error_code=exc.code, reason=exc.message))

        report = final_report(route_plan, results, replan_events)
        await ctx.memory.remember("lab_workstation:last_report", report)
        await ctx.report.say(report["summary"])
        return report
    except RouteError as exc:
        return {"success": False, "error_code": exc.code, "reason": exc.message, "route": [], "results": []}
    except AgenticRuntimeError as exc:
        return {"success": False, "error_code": exc.code, "reason": exc.message, "route": [], "results": []}
    except Exception as exc:
        try:
            await ctx.robot.stop(reason="lab_workstation_unexpected_error")
        except Exception:
            pass
        return {"success": False, "error_code": UNEXPECTED_ERROR, "reason": str(exc), "route": [], "results": []}


async def _resolve_targets(ctx, target_names: list[str]) -> dict[str, PlaceTarget]:
    resolved: dict[str, PlaceTarget] = {}
    for name in target_names:
        place = place_target_from_ref(await ctx.world.resolve_place(name))
        if not place.allowed:
            raise RouteError(FORBIDDEN_ZONE, f"place is forbidden: {name}")
        resolved[name] = place
    return resolved


async def _resolve_return_target(ctx, return_to: str | None) -> PlaceTarget | None:
    if not return_to:
        return None
    try:
        place = place_target_from_ref(await ctx.world.resolve_place(return_to))
    except AgenticRuntimeError as exc:
        raise RouteError(PLACE_NOT_FOUND, f"return place unavailable: {return_to} ({exc.code})") from exc
    if not place.allowed:
        raise RouteError(FORBIDDEN_ZONE, f"return place is forbidden: {return_to}")
    return place


async def _resolve_initial_target_order(
    ctx,
    *,
    targets: str | list[str] | None,
    route_mode: str,
    user_instruction: str | None,
    llm_fallback_route_mode: str,
) -> tuple[list[str], str, dict[str, Any] | None]:
    instruction = _raw_instruction_from_targets(targets, user_instruction)
    if route_mode != "llm_semantic":
        target_names = validate_targets(parse_targets(targets))
        return target_names, _instruction_from_targets(targets, target_names, user_instruction), None

    try:
        proposal = await plan_llm_target_order(ctx, user_instruction=instruction)
        metadata = proposal.to_metadata()
        metadata["llm_stage"] = "target_order_from_user_instruction"
        metadata["source_instruction"] = instruction
        return validate_targets(proposal.ordered_targets), instruction, metadata
    except RouteError as exc:
        if llm_fallback_route_mode == "none":
            raise RouteError(LLM_ROUTE_PLANNING_FAILED, f"LLM target order failed: {exc.code}: {exc.message}") from exc
        target_names = validate_targets(parse_targets(targets))
        return (
            target_names,
            _instruction_from_targets(targets, target_names, user_instruction),
            fallback_metadata(route_mode="global_shortest", reason=exc.message, error_code=exc.code),
        )
    except AgenticRuntimeError as exc:
        if llm_fallback_route_mode == "none":
            raise RouteError(LLM_ROUTE_PLANNING_FAILED, f"LLM target order failed: {exc.code}: {exc.message}") from exc
        target_names = validate_targets(parse_targets(targets))
        return (
            target_names,
            _instruction_from_targets(targets, target_names, user_instruction),
            fallback_metadata(route_mode="global_shortest", reason=exc.message, error_code=exc.code),
        )


def _validated_robot_pose(state) -> Pose2D:
    if bool(getattr(state, "estop_pressed", False)):
        raise RouteError(ROBOT_NOT_READY, "robot is in estop state")
    if not bool(getattr(state, "is_localized", False)):
        raise RouteError(ROBOT_NOT_LOCALIZED, "robot is not localized")
    pose_data = dict(getattr(state, "pose", {}) or {})
    return pose_from_mapping(pose_data, frame_id=str(pose_data.get("frame_id", "map")))


async def _navigate_with_replan(
    ctx,
    step: RouteStep,
    current_target: PlaceTarget,
    remaining_targets: list[PlaceTarget],
    return_target: PlaceTarget | None,
    route_mode: str,
    cost_model: str,
    cost_lookup,
    user_instruction: str,
    llm_fallback_route_mode: str,
    replan_count: int,
    max_replans: int,
    replan_events: list[dict[str, Any]],
) -> dict[str, Any]:
    try:
        await ctx.report.say(f"正在前往{step.place_name}。")
        await ctx.robot.navigate_to(step.place_name, timeout_s=120)
        return {"action": "arrived"}
    except AgenticRuntimeError as exc:
        if replan_count < max_replans:
            state = await ctx.robot.get_state()
            start_pose = _validated_robot_pose(state)
            replanned_targets = [current_target, *remaining_targets]
            new_plan = await _plan_route(
                ctx,
                start_pose=start_pose,
                targets=replanned_targets,
                return_to=return_target,
                route_mode=route_mode,
                cost_model=cost_model,
                cost_lookup=cost_lookup,
                user_instruction=f"{user_instruction}。导航到{step.place_name}失败后，从当前位置重新规划剩余巡检点。",
                llm_fallback_route_mode=llm_fallback_route_mode,
            )
            event = {
                "reason": exc.code,
                "failed_place": step.place_name,
                "from_pose": start_pose.to_dict(),
                "new_route": new_plan.route,
            }
            replan_events.append(event)
            await ctx.memory.remember(f"lab_workstation:replan:{len(replan_events)}", event)
            await ctx.report.say(f"{step.place_name} 导航失败，已根据当前位置重新规划剩余路线。")
            return {"action": "replanned", "steps": list(new_plan.steps)}

        answer = await ctx.human.ask(
            question=f"导航到{step.place_name}失败：{exc.code}。请选择处理方式。",
            options=["重试", "跳过", "取消任务"],
            timeout_s=60,
            require_confirmation=True,
        )
        if answer.answer == "重试":
            try:
                await ctx.robot.navigate_to(step.place_name, timeout_s=120)
                return {"action": "arrived"}
            except AgenticRuntimeError as retry_exc:
                return {"action": "cancelled", "reason": retry_exc.message}
        if answer.answer == "跳过":
            return {"action": "skipped", "reason": exc.message}
        return {"action": "cancelled", "reason": exc.message}


async def _inspect_step(
    ctx,
    step: RouteStep,
    *,
    inspection_mode: str,
    allow_arm_motion: bool,
    assume_yes: bool,
    require_photo_llm: bool,
) -> dict[str, Any]:
    if inspection_mode == INSPECTION_MODE_MULTI_ANGLE_PHOTO:
        return await _multi_angle_photo_inspection(
            ctx,
            step,
            allow_arm_motion=allow_arm_motion,
            assume_yes=assume_yes,
            require_photo_llm=require_photo_llm,
        )
    try:
        inspection = await ctx.robot.inspect_area(step.place_name, timeout_s=60)
        status = "completed" if inspection.success else "failed"
        error_code = "" if inspection.success else (inspection.error_code or INSPECTION_FAILED)
        return {
            "place": step.place_name,
            "status": status,
            "summary": inspection.summary,
            "objects": list(inspection.objects),
            "anomalies": list(inspection.anomalies),
            "evidence_path": inspection.evidence_path,
            "evidence": dict(inspection.evidence),
            "error_code": error_code,
            "reason": inspection.reason,
        }
    except AgenticRuntimeError as exc:
        return _step_result(step.place_name, "failed", error_code=exc.code, reason=exc.message)


async def _multi_angle_photo_inspection(
    ctx,
    step: RouteStep,
    *,
    allow_arm_motion: bool,
    assume_yes: bool,
    require_photo_llm: bool,
) -> dict[str, Any]:
    try:
        plan = await _plan_workstation_photo(ctx, step.place_name, require_photo_llm=require_photo_llm)
        validated = _validate_workstation_photo_plan(plan, allow_arm_motion=allow_arm_motion, assume_yes=assume_yes)
        result = await execute_photo_plan(ctx, validated)
        status = "completed" if result.get("success") else "failed"
        capture_steps = [item for item in result.get("steps", []) if item.get("type") == "capture_photo"]
        evidence_path = _first_evidence_path(capture_steps)
        summary = str(result.get("user_summary") or f"{step.place_name} 多角度拍照完成")
        if status == "failed":
            summary = str(result.get("reason") or summary)
        return {
            "place": step.place_name,
            "status": status,
            "summary": summary,
            "objects": [],
            "anomalies": [],
            "evidence_path": evidence_path,
            "evidence": {
                "inspection_mode": INSPECTION_MODE_MULTI_ANGLE_PHOTO,
                "photo_plan": _compact_photo_plan(validated),
                "photo_result": result,
                "capture_count": len([item for item in capture_steps if item.get("success")]),
            },
            "error_code": "" if status == "completed" else str(result.get("error_code") or INSPECTION_FAILED),
            "reason": "" if status == "completed" else str(result.get("reason") or "multi-angle photo inspection failed"),
        }
    except PhotoPlanValidationError as exc:
        return _step_result(step.place_name, "failed", error_code=exc.code, reason=exc.reason)
    except AgenticRuntimeError as exc:
        return _step_result(step.place_name, "failed", error_code=exc.code, reason=exc.message)
    except Exception as exc:
        return _step_result(step.place_name, "failed", error_code=INSPECTION_FAILED, reason=str(exc))


async def _dry_run_inspections(
    ctx,
    route_plan: RoutePlan,
    *,
    inspection_mode: str,
    require_photo_llm: bool,
) -> list[dict[str, Any]]:
    planned: list[dict[str, Any]] = []
    for step in route_plan.steps:
        if not step.inspect:
            continue
        if inspection_mode == INSPECTION_MODE_INSPECT_AREA:
            planned.append(
                {
                    "place": step.place_name,
                    "inspection_mode": INSPECTION_MODE_INSPECT_AREA,
                    "actions": [{"type": "robot.inspect_area", "place": step.place_name, "timeout_s": 60}],
                }
            )
            continue
        try:
            plan = await _plan_workstation_photo(ctx, step.place_name, require_photo_llm=require_photo_llm)
            validated = _validate_workstation_photo_plan(plan, allow_arm_motion=True, assume_yes=True)
            planned.append(
                {
                    "place": step.place_name,
                    "inspection_mode": INSPECTION_MODE_MULTI_ANGLE_PHOTO,
                    "photo_plan": _compact_photo_plan(validated),
                    "actions": _photo_plan_actions(validated),
                }
            )
        except PhotoPlanValidationError as exc:
            planned.append(
                {
                    "place": step.place_name,
                    "inspection_mode": INSPECTION_MODE_MULTI_ANGLE_PHOTO,
                    "error_code": exc.code,
                    "reason": exc.reason,
                    "actions": [],
                }
            )
    return planned


async def _plan_workstation_photo(ctx, place_name: str, *, require_photo_llm: bool) -> dict[str, Any]:
    task = {
        "text": f"给{place_name}拍一组多角度照片并验证差异，必须包含中心、左转、右转、上方四个受控相机姿态。",
        "target": place_name,
        "require_llm": bool(require_photo_llm),
    }
    plan = await asyncio.to_thread(plan_photo_task, task, llm_chat=getattr(ctx.executor, "llm_chat", None))
    return _normalize_workstation_photo_plan(plan, place_name)


def _validate_workstation_photo_plan(plan: dict[str, Any], *, allow_arm_motion: bool, assume_yes: bool) -> dict[str, Any]:
    return validate_photo_plan(plan, allow_arm_motion=allow_arm_motion, assume_yes=assume_yes)


def _normalize_workstation_photo_plan(plan: dict[str, Any], place_name: str) -> dict[str, Any]:
    """Keep LLM metadata, but enforce the workstation inspection photo contract."""
    normalized = dict(plan)
    normalized["target"] = place_name
    if normalized.get("intent") != "multi_angle_capture":
        return normalized

    steps: list[dict[str, Any]] = []
    for pose in PHOTO_INSPECTION_POSES:
        steps.append({"type": "arm_named_action", "name": pose, "timeout_s": 8})
        steps.append(
            {
                "type": "capture_photo",
                "target": place_name,
                "label": PHOTO_INSPECTION_LABELS[pose],
                "timeout_s": 5,
            }
        )
    steps.append({"type": "verify_photo_differences", "method": "deterministic_cv_metrics", "min_difference_score": 0.08})
    steps.append({"type": "arm_named_action", "name": "arm_home", "timeout_s": 8})
    normalized["steps"] = steps
    normalized["requires_motion"] = True
    normalized["needs_confirmation"] = True
    normalized["risk_class"] = "named_motion"
    normalized["user_summary"] = str(normalized.get("user_summary") or f"{place_name} 多角度拍照巡检")
    return normalized


def _compact_photo_plan(plan: dict[str, Any]) -> dict[str, Any]:
    return {
        "plan_id": str(plan.get("plan_id", "")),
        "planner_mode": str(plan.get("planner_mode", "")),
        "intent": str(plan.get("intent", "")),
        "risk_class": str(plan.get("risk_class", "")),
        "requires_motion": bool(plan.get("requires_motion", False)),
        "needs_confirmation": bool(plan.get("needs_confirmation", False)),
        "target": str(plan.get("target", "")),
        "steps": _photo_plan_actions(plan),
        "user_summary": str(plan.get("user_summary", "")),
        "inspection_contract": "lab_workstation_multi_angle_v1",
    }


def _photo_plan_actions(plan: dict[str, Any]) -> list[dict[str, Any]]:
    actions: list[dict[str, Any]] = []
    for step in plan.get("steps", []):
        item = {"type": str(step.get("type", ""))}
        for key in ("name", "target", "label", "timeout_s", "method", "min_difference_score"):
            if key in step:
                item[key] = step[key]
        actions.append(item)
    return actions


def _first_evidence_path(captures: list[dict[str, Any]]) -> str:
    for item in captures:
        for key in ("app_image_path", "raw_evidence_image_path", "image_path"):
            value = str(item.get(key) or "")
            if value:
                return value
    return ""


def _step_result(
    place: str,
    status: str,
    *,
    error_code: str = "",
    reason: str = "",
) -> dict[str, Any]:
    return {
        "place": place,
        "status": status,
        "summary": reason,
        "objects": [],
        "anomalies": [],
        "evidence_path": "",
        "evidence": {},
        "error_code": error_code,
        "reason": reason,
    }


def _has_critical_anomaly(result: dict[str, Any]) -> bool:
    return bool(CRITICAL_ANOMALIES.intersection(set(str(item) for item in result.get("anomalies", []))))


def _route_cost_lookup(cost_model: str):
    if cost_model == "euclidean":
        return None
    if cost_model == "occupancy_grid_astar":
        planner = OccupancyGridPlanner.from_map_yaml()

        @lru_cache(maxsize=512)
        def distance_between(a: Pose2D, b: Pose2D) -> float:
            return planner.distance_between(a, b)

        return distance_between
    raise RouteError(ROUTE_PLANNING_FAILED, f"unsupported cost model: {cost_model}")


async def _plan_route(
    ctx,
    *,
    start_pose: Pose2D,
    targets: list[PlaceTarget],
    return_to: PlaceTarget | None,
    route_mode: str,
    cost_model: str,
    cost_lookup,
    user_instruction: str,
    llm_fallback_route_mode: str,
    target_order_metadata: dict[str, Any] | None = None,
) -> RoutePlan:
    if route_mode != "llm_semantic":
        return plan_global_route(
            start_pose=start_pose,
            targets=targets,
            return_to=return_to,
            route_mode=route_mode,
            cost_model=cost_model,
            cost_lookup=cost_lookup,
        )

    if target_order_metadata is not None:
        return plan_global_route(
            start_pose=start_pose,
            targets=targets,
            return_to=return_to,
            route_mode="llm_semantic",
            cost_model=cost_model,
            cost_lookup=cost_lookup,
            planner_metadata=target_order_metadata,
        )

    try:
        proposal = await plan_llm_route_order(
            ctx,
            user_instruction=user_instruction,
            start_pose=start_pose,
            targets=targets,
            return_to=return_to,
            cost_model=cost_model,
            cost_lookup=cost_lookup,
        )
        targets_by_name = {target.name: target for target in targets}
        ordered_targets = [targets_by_name[name] for name in proposal.ordered_targets]
        return plan_global_route(
            start_pose=start_pose,
            targets=ordered_targets,
            return_to=return_to,
            route_mode="llm_semantic",
            cost_model=cost_model,
            cost_lookup=cost_lookup,
            planner_metadata=proposal.to_metadata(),
        )
    except RouteError as exc:
        if exc.code != LLM_ROUTE_ORDER_INVALID:
            raise
        return _fallback_route_after_llm_failure(
            start_pose=start_pose,
            targets=targets,
            return_to=return_to,
            cost_model=cost_model,
            cost_lookup=cost_lookup,
            llm_fallback_route_mode=llm_fallback_route_mode,
            error_code=exc.code,
            reason=exc.message,
        )
    except AgenticRuntimeError as exc:
        return _fallback_route_after_llm_failure(
            start_pose=start_pose,
            targets=targets,
            return_to=return_to,
            cost_model=cost_model,
            cost_lookup=cost_lookup,
            llm_fallback_route_mode=llm_fallback_route_mode,
            error_code=exc.code,
            reason=exc.message,
        )


def _fallback_route_after_llm_failure(
    *,
    start_pose: Pose2D,
    targets: list[PlaceTarget],
    return_to: PlaceTarget | None,
    cost_model: str,
    cost_lookup,
    llm_fallback_route_mode: str,
    error_code: str,
    reason: str,
) -> RoutePlan:
    if llm_fallback_route_mode == "none":
        raise RouteError(LLM_ROUTE_PLANNING_FAILED, f"LLM route planning failed: {error_code}: {reason}")
    if llm_fallback_route_mode != "global_shortest":
        raise RouteError(ROUTE_PLANNING_FAILED, f"unsupported LLM fallback route mode: {llm_fallback_route_mode}")
    return plan_global_route(
        start_pose=start_pose,
        targets=targets,
        return_to=return_to,
        route_mode="global_shortest",
        cost_model=cost_model,
        cost_lookup=cost_lookup,
        planner_metadata=fallback_metadata(route_mode="global_shortest", reason=reason, error_code=error_code),
    )


def _instruction_from_targets(
    targets: str | list[str] | None,
    target_names: list[str],
    user_instruction: str | None,
) -> str:
    if user_instruction:
        return user_instruction
    if isinstance(targets, str) and targets.strip():
        return targets.strip()
    return "巡检" + "，".join(target_names)


def _raw_instruction_from_targets(targets: str | list[str] | None, user_instruction: str | None) -> str:
    if user_instruction:
        return user_instruction
    if isinstance(targets, str) and targets.strip():
        return targets.strip()
    if targets is None:
        return "巡检全部工位"
    target_names = [str(item).strip() for item in targets if str(item).strip()]
    return "巡检" + "，".join(target_names)

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from lab_workstation_inspection_agent.errors import LLM_ROUTE_ORDER_INVALID
from lab_workstation_inspection_agent.models import PlaceTarget, Pose2D
from lab_workstation_inspection_agent.route import ALL_WORKSTATIONS, RouteError, distance


@dataclass(frozen=True)
class LLMRouteOrder:
    ordered_targets: list[str]
    policy: str = "llm_semantic"
    reason: str = ""
    confidence: float = 0.0
    warnings: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    def to_metadata(self) -> dict[str, Any]:
        return {
            "planner": "llm_semantic",
            "ordered_targets": list(self.ordered_targets),
            "policy": self.policy,
            "reason": self.reason,
            "confidence": self.confidence,
            "warnings": list(self.warnings),
            "raw": dict(self.raw),
        }


async def plan_llm_route_order(
    ctx,
    *,
    user_instruction: str,
    start_pose: Pose2D,
    targets: list[PlaceTarget],
    return_to: PlaceTarget | None,
    cost_model: str,
    cost_lookup: Callable[[Pose2D, Pose2D], float] | None = None,
) -> LLMRouteOrder:
    payload = {
        "user_instruction": user_instruction,
        "task": "order_lab_workstation_inspection_targets",
        "cost_model": cost_model,
        "start": {"name": "当前位置", "pose": start_pose.to_dict()},
        "return_to": return_to.to_dict() if return_to is not None else None,
        "requested_targets": [target.name for target in targets],
        "target_places": [target.to_dict() for target in targets],
        "distance_matrix_m": _distance_matrix(start_pose, targets, return_to, cost_lookup),
    }
    result = await ctx.llm.chat_json(
        system_prompt=_system_prompt(),
        user_prompt=json.dumps(payload, ensure_ascii=False, sort_keys=True),
    )
    return validate_llm_route_order(result, [target.name for target in targets])


async def plan_llm_target_order(
    ctx,
    *,
    user_instruction: str,
    allowed_targets: list[str] | None = None,
) -> LLMRouteOrder:
    allowed = list(allowed_targets or ALL_WORKSTATIONS)
    payload = {
        "user_instruction": user_instruction,
        "task": "parse_lab_workstation_inspection_target_order",
        "allowed_targets": allowed,
    }
    result = await ctx.llm.chat_json(
        system_prompt=_target_order_system_prompt(),
        user_prompt=json.dumps(payload, ensure_ascii=False, sort_keys=True),
    )
    return validate_llm_target_order(result, allowed)


def validate_llm_route_order(payload: dict[str, Any], requested_targets: list[str]) -> LLMRouteOrder:
    requested = list(requested_targets)
    allowed = set(requested)
    raw_order = payload.get("ordered_targets")
    if not isinstance(raw_order, list):
        raise RouteError(LLM_ROUTE_ORDER_INVALID, "LLM route output requires ordered_targets list")

    ordered: list[str] = []
    warnings: list[str] = []
    for raw_item in raw_order:
        name = _normalize_target_name(str(raw_item))
        if name not in allowed:
            raise RouteError(LLM_ROUTE_ORDER_INVALID, f"LLM route output contains unknown target: {raw_item}")
        if name in ordered:
            warnings.append(f"duplicate target removed: {name}")
            continue
        ordered.append(name)

    missing = [name for name in requested if name not in ordered]
    if missing:
        ordered.extend(missing)
        warnings.append(f"missing targets appended: {', '.join(missing)}")
    if not ordered:
        raise RouteError(LLM_ROUTE_ORDER_INVALID, "LLM route output did not contain any valid target")

    return LLMRouteOrder(
        ordered_targets=ordered,
        policy=str(payload.get("policy") or "llm_semantic"),
        reason=str(payload.get("reason") or ""),
        confidence=_confidence(payload.get("confidence")),
        warnings=warnings,
        raw=payload,
    )


def validate_llm_target_order(payload: dict[str, Any], allowed_targets: list[str] | None = None) -> LLMRouteOrder:
    allowed = list(allowed_targets or ALL_WORKSTATIONS)
    allowed_set = set(allowed)
    raw_order = payload.get("ordered_targets")
    if not isinstance(raw_order, list):
        raise RouteError(LLM_ROUTE_ORDER_INVALID, "LLM target parser output requires ordered_targets list")

    ordered: list[str] = []
    warnings: list[str] = []
    for raw_item in raw_order:
        name = _normalize_target_name(str(raw_item))
        if name not in allowed_set:
            raise RouteError(LLM_ROUTE_ORDER_INVALID, f"LLM target parser output contains unknown target: {raw_item}")
        if name in ordered:
            warnings.append(f"duplicate target removed: {name}")
            continue
        ordered.append(name)

    if not ordered:
        raise RouteError(LLM_ROUTE_ORDER_INVALID, "LLM target parser output did not contain any valid target")

    return LLMRouteOrder(
        ordered_targets=ordered,
        policy=str(payload.get("policy") or "llm_target_order"),
        reason=str(payload.get("reason") or ""),
        confidence=_confidence(payload.get("confidence")),
        warnings=warnings,
        raw=payload,
    )


def fallback_metadata(*, route_mode: str, reason: str, error_code: str) -> dict[str, Any]:
    return {
        "planner": route_mode,
        "llm_planner": {
            "status": "fallback",
            "error_code": error_code,
            "reason": reason,
        },
    }


def _system_prompt() -> str:
    return (
        "你是实验室巡检 Agent 的语义路线规划器。"
        "你只决定工位访问顺序，不控制机器人，不输出速度、动作、中间件或底盘命令。"
        "必须输出原始 JSON object，不要 markdown。"
        "JSON schema: {"
        "\"ordered_targets\":[\"工位1\"],"
        "\"policy\":\"user_requested|by_number|human_natural|shortest_loop|priority_first|other\","
        "\"reason\":\"short reason\","
        "\"confidence\":0.0"
        "}。"
        "ordered_targets 必须且只能使用 requested_targets 里的名字，每个目标恰好出现一次，不要包含 return_to。"
        "如果用户明确表达顺序，优先遵循用户顺序；如果用户要求最快或最短，参考 distance_matrix_m。"
        "如果没有明确偏好，选择适合人类理解且路径合理的巡检顺序。"
    )


def _target_order_system_prompt() -> str:
    return (
        "你是实验室巡检 Agent 的自然语言目标顺序解析器。"
        "你的唯一任务是把用户输入转换为要巡检的工位访问顺序。"
        "你不控制机器人，不输出速度、导航点、ROS、底层导航栈、底盘命令或车库返回点。"
        "必须输出原始 JSON object，不要 markdown。"
        "JSON schema: {"
        "\"ordered_targets\":[\"工位1\"],"
        "\"policy\":\"user_requested|by_number|human_natural|all_workstations|other\","
        "\"reason\":\"short reason\","
        "\"confidence\":0.0"
        "}。"
        "ordered_targets 必须只能从 allowed_targets 中选择。"
        "如果用户明确给出顺序，严格按用户顺序输出。"
        "如果用户说全部、所有或全体工位，输出 allowed_targets 的自然巡检顺序。"
        "不要凭空增加不存在的工位，不要输出 return_to。"
    )


def _distance_matrix(
    start_pose: Pose2D,
    targets: list[PlaceTarget],
    return_to: PlaceTarget | None,
    cost_lookup: Callable[[Pose2D, Pose2D], float] | None,
) -> list[dict[str, Any]]:
    nodes: list[tuple[str, Pose2D]] = [("当前位置", start_pose)]
    nodes.extend((target.name, target.pose) for target in targets)
    if return_to is not None:
        nodes.append((f"返回:{return_to.name}", return_to.pose))

    rows: list[dict[str, Any]] = []
    for from_name, from_pose in nodes:
        for to_name, to_pose in nodes:
            if from_name == to_name:
                continue
            leg = float(cost_lookup(from_pose, to_pose)) if cost_lookup is not None else distance(from_pose, to_pose)
            rows.append({"from": from_name, "to": to_name, "distance_m": round(leg, 3)})
    return rows


def _normalize_target_name(value: str) -> str:
    text = value.strip()
    match = re.fullmatch(r"(?:工位)?\s*(\d+)\s*(?:号)?(?:工位)?", text)
    if match:
        return f"工位{int(match.group(1))}"
    return text


def _confidence(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(1.0, number))

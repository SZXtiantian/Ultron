from __future__ import annotations

from typing import Any

from .models import RoutePlan


def route_summary(plan: RoutePlan) -> str:
    route = " -> ".join(plan.route)
    return f"已规划巡检路线：{route}，估算距离 {plan.total_estimated_distance_m:.2f} 米。"


def final_report(route_plan: RoutePlan, results: list[dict[str, Any]], replan_events: list[dict[str, Any]]) -> dict[str, Any]:
    completed = [item["place"] for item in results if item.get("status") == "completed"]
    skipped = [item["place"] for item in results if item.get("status") == "skipped"]
    failed = [item["place"] for item in results if item.get("status") == "failed"]
    anomalies = [
        {"place": item["place"], "anomalies": item.get("anomalies", [])}
        for item in results
        if item.get("anomalies")
    ]
    success = not failed
    summary = f"巡检完成：完成 {len(completed)} 个，跳过 {len(skipped)} 个，失败 {len(failed)} 个。"
    if anomalies:
        summary += f" 发现异常 {len(anomalies)} 处。"
    return {
        "success": success,
        "error_code": "" if success else "INSPECTION_INCOMPLETE",
        "summary": summary,
        "route": route_plan.route,
        "route_plan": route_plan.to_dict(),
        "completed": completed,
        "skipped": skipped,
        "failed": failed,
        "anomalies": anomalies,
        "results": results,
        "replan_events": replan_events,
    }

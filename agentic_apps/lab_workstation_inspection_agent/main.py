from __future__ import annotations

from typing import Any


async def run(
    ctx,
    targets: str | list[str] | None = "all",
    return_to: str | None = "门口",
    route_mode: str = "llm_semantic",
    cost_model: str = "occupancy_grid_astar",
    speed_profile: str = "workstation_slow",
    max_replans: int = 2,
    user_instruction: str | None = None,
    llm_fallback_route_mode: str = "global_shortest",
    inspection_mode: str = "multi_angle_photo",
    allow_arm_motion: bool = False,
    assume_yes: bool = False,
    require_photo_llm: bool = True,
    dry_run: bool = False,
    **_dispatch_metadata: Any,
) -> dict[str, Any]:
    result = await ctx.call_skill(
        "lab_workstation.inspect",
        {
            "targets": targets,
            "return_to": return_to,
            "route_mode": route_mode,
            "cost_model": cost_model,
            "speed_profile": speed_profile,
            "max_replans": max_replans,
            "user_instruction": user_instruction,
            "llm_fallback_route_mode": llm_fallback_route_mode,
            "inspection_mode": inspection_mode,
            "allow_arm_motion": allow_arm_motion,
            "assume_yes": assume_yes,
            "require_photo_llm": require_photo_llm,
            "dry_run": dry_run,
        },
    )
    payload = dict(result.data)
    payload.setdefault("success", result.success)
    if not result.success:
        payload.setdefault("error_code", result.error_code)
        payload.setdefault("reason", result.reason)
    return payload

from pathlib import Path


def test_color_block_lift_is_planned_after_gripper_close():
    bridge_source = (
        Path(__file__).resolve().parents[2]
        / "ros2_bridge_src"
        / "agentic_capability_bridge"
        / "agentic_capability_bridge"
        / "manipulation_bridge_node.py"
    ).read_text(encoding="utf-8")

    plan_body = _method_body(bridge_source, "_plan_color_block_pick")
    execute_body = _method_body(bridge_source, "_execute_pick_motion")

    assert "lift_position = list(arm_position)" not in plan_body
    assert '"lift_position_m": []' in plan_body
    assert '"lift_pulse": []' in plan_body
    assert 'lift_position = list(plan["pick_position_m"])' in execute_body
    assert execute_body.index('"closing_gripper"') < execute_body.index('"planning_lift_after_grip"')
    assert execute_body.index('"planning_lift_after_grip"') < execute_body.index('"lifting"')


def _method_body(source: str, name: str) -> str:
    marker = f"    def {name}"
    start = source.index(marker)
    next_method = source.find("\n    def ", start + len(marker))
    if next_method == -1:
        return source[start:]
    return source[start:next_method]

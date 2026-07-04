import asyncio
import json
import time

import pytest

from agentic_runtime import nl_gateway
from agentic_runtime.nl_gateway import GatewayFlags, _flags_from_args, build_parser, _service_name_from_line


def test_nl_gateway_parser_defaults_to_real():
    args = build_parser().parse_args(["--json", "拍一张照片"])
    flags = _flags_from_args(args)
    assert flags.real is True
    assert flags.json is True


def test_nl_gateway_parser_does_not_expose_mock_flag():
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(["--mock", "--json", "拍一张照片"])
    assert exc.value.code == 2


def test_nl_gateway_parser_real_flags():
    args = build_parser().parse_args(["--real", "--allow-arm-motion", "--yes", "拍一组多角度照片"])
    flags = _flags_from_args(args)
    assert flags.real is True
    assert flags.allow_arm_motion is True
    assert flags.assume_yes is True


def test_nl_gateway_service_line_parser():
    assert _service_name_from_line("/agentic/robot/stop [agentic_msgs/srv/StopRobot]") == "/agentic/robot/stop"


def test_color_block_command_llm_builds_green_hold_plan():
    llm = nl_gateway._ColorBlockCommandLLM(  # noqa: SLF001
        user_text="夹起绿色方块",
        color="green",
        place_target="hold_position",
    )

    plan = llm.chat_json(
        system_prompt="You plan a color-block manipulation task for an Agentic OS Agent App.",
        user_prompt="User task: 夹起绿色方块",
    )

    assert plan["planner_mode"] == "llm"
    assert plan["target_color"] == "green"
    assert plan["place_target"] == "hold_position"
    assert plan["steps"][0] == "prepare_arm_pose"
    assert plan["steps"][-1] == "place_color_block"


def test_nl_gateway_reports_ros_bridge_unavailable(monkeypatch):
    monkeypatch.setattr(nl_gateway, "_ensure_real_bridge_ready", lambda flags: False)

    result = asyncio.run(nl_gateway.dispatch_text("拍一张照片", GatewayFlags(json=True)))

    assert result["success"] is False
    assert result["error_code"] == "ROS_BRIDGE_UNAVAILABLE"


def test_progress_printer_discovers_live_app_session(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("AGENTIC_VAR", str(tmp_path / "var"))
    printer = nl_gateway._ProgressPrinter("夹起绿色方块")  # noqa: SLF001
    session_dir = tmp_path / "var" / "sessions" / "sess_live"
    session_dir.mkdir(parents=True)
    (session_dir / "session.json").write_text(
        json.dumps(
            {
                "session_id": "sess_live",
                "app_id": "color_block_grasper_agent",
                "status": "running",
                "created_at": "2026-07-01T00:00:00+00:00",
                "task": {"text": "夹起绿色方块"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    syscall_records = [
        {
            "syscall_id": "syscall_pick",
            "name": "manipulation.pick_color_block",
            "skill_name": "manipulation.pick_color_block",
            "status": "executing",
        },
        {
            "syscall_id": "syscall_pick",
            "name": "manipulation.pick_color_block",
            "skill_name": "manipulation.pick_color_block",
            "status": "done",
            "result": {"data": {"result": {"execution_strategy": "ik_color_block_pick", "duration_s": 6.2}}},
        },
    ]
    (session_dir / "syscalls.jsonl").write_text(
        "\n".join(json.dumps(record, ensure_ascii=False) for record in syscall_records) + "\n",
        encoding="utf-8",
    )

    printer.poll()

    output = capsys.readouterr().out
    assert "[开始] 执行抓取动作" in output
    assert "[完成] 执行抓取动作: strategy=ik_color_block_pick, duration=6.2s" in output


def test_progress_monitor_prints_while_dispatch_is_blocked(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("AGENTIC_VAR", str(tmp_path / "var"))

    async def fake_dispatch(user_text, flags):
        session_dir = tmp_path / "var" / "sessions" / "sess_blocking"
        session_dir.mkdir(parents=True)
        (session_dir / "session.json").write_text(
            json.dumps(
                {
                    "session_id": "sess_blocking",
                    "app_id": "color_block_grasper_agent",
                    "status": "running",
                    "created_at": "2026-07-01T00:00:00+00:00",
                    "task": {"text": user_text},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (session_dir / "syscalls.jsonl").write_text(
            json.dumps(
                {
                    "syscall_id": "syscall_pick_blocking",
                    "name": "manipulation.pick_color_block",
                    "skill_name": "manipulation.pick_color_block",
                    "status": "executing",
                },
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if "[开始] 执行抓取动作" in capsys.readouterr().out:
                break
            time.sleep(0.05)
        else:
            pytest.fail("progress was not printed before blocking dispatch returned")
        return {"success": True, "status": "completed"}

    monkeypatch.setattr(nl_gateway, "dispatch_text", fake_dispatch)

    result = asyncio.run(nl_gateway.dispatch_text_with_progress("夹起红色方块", GatewayFlags()))

    assert result["success"] is True

from __future__ import annotations

import argparse
import asyncio
import contextlib
import io
import json
import os
import subprocess
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from agentic_runtime.config import find_repo_root
from agentic_runtime.dispatcher import DispatcherAgent
from agentic_runtime.server import RuntimeServer


BRIDGE_SCRIPT = Path(
    os.environ.get(
        "AGENTIC_ROBOT_SKILLS_SCRIPT",
        os.environ.get("AGENTIC_ROBOT_BRIDGE_SCRIPT", find_repo_root() / "scripts" / "run_robot_skills.sh"),
    )
)
BRIDGE_LOG = Path("/tmp/agentic_nl_gateway_bridge.log")
REQUIRED_BRIDGE_SERVICES = {
    "/agentic/robot/get_state",
    "/agentic/perception/capture_photo",
    "/agentic/safety/check",
    "/agentic/robot/stop",
}
BRIDGE_PROCESS_PATTERN = "ros2 launch agentic_capability_bridge robot_test.launch.py"
EXIT_WORDS = {"退出", "exit", "quit", "q", "bye"}
COLOR_BLOCK_APP_ID = "color_block_grasper_agent"
COLOR_ZH = {
    "red": "红色",
    "green": "绿色",
    "blue": "蓝色",
    "yellow": "黄色",
}


@dataclass(frozen=True)
class GatewayFlags:
    real: bool = True
    json: bool = False
    allow_arm_motion: bool = False
    assume_yes: bool = False
    show_plan: bool = False
    dry_run: bool = False
    no_llm: bool = False
    require_llm: bool = False
    forced_app_id: str | None = None
    tasks_limit: int = 20


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agentic")
    parser.add_argument("--real", action="store_true", default=False)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--allow-arm-motion", action="store_true")
    parser.add_argument("--yes", action="store_true")
    parser.add_argument("--show-plan", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-llm", action="store_true")
    parser.add_argument("--require-llm", action="store_true")
    parser.add_argument("--app", dest="forced_app_id")
    parser.add_argument("--tasks-limit", type=int, default=20)
    parser.add_argument("text", nargs="*")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    flags = _flags_from_args(args)
    text = " ".join(args.text).strip()
    if text:
        return asyncio.run(run_once(text, flags))
    return asyncio.run(run_interactive(flags))


async def run_once(user_text: str, flags: GatewayFlags) -> int:
    if user_text.strip() in EXIT_WORDS:
        return 0
    result = await dispatch_text_with_progress(user_text, flags)
    print_result(result, as_json=flags.json)
    return 0 if bool(result.get("success")) else 1


async def dispatch_text_with_progress(user_text: str, flags: GatewayFlags) -> dict[str, Any]:
    if flags.json:
        return await dispatch_text(user_text, flags)
    printer = _ProgressPrinter(user_text)
    stop_event = threading.Event()
    monitor = threading.Thread(target=_monitor_progress_blocking, args=(stop_event, printer), daemon=True)
    monitor.start()
    try:
        return await dispatch_text(user_text, flags)
    finally:
        stop_event.set()
        monitor.join(timeout=2.0)
        printer.poll()


async def dispatch_text(user_text: str, flags: GatewayFlags) -> dict[str, Any]:
    if flags.real and _likely_needs_real_bridge(user_text, flags) and not _ensure_real_bridge_ready(flags):
        return {
            "success": False,
            "status": "failed",
            "error_code": "ROS_BRIDGE_UNAVAILABLE",
            "message": "AgenticOS real bridge services are unavailable",
        }
    with _operator_intervention_env(flags):
        server = RuntimeServer.create()
        _install_color_block_command_llm(server, user_text, flags)
        dispatcher = DispatcherAgent(server)
        if flags.json:
            with contextlib.redirect_stdout(io.StringIO()):
                return await dispatcher.arun(user_text, flags)
        return await dispatcher.arun(user_text, flags)


async def run_interactive(flags: GatewayFlags) -> int:
    print("AgenticOS ready. 输入 `帮助` 查看命令，输入 `退出` 结束。")
    while True:
        try:
            text = input("agentic> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 130
        if not text:
            continue
        if text in EXIT_WORDS:
            return 0
        result = await dispatch_text_with_progress(text, flags)
        print_result(result, as_json=flags.json)
        if result.get("error_code") == "DISPATCH_CONFIRMATION_REQUIRED":
            answer = input("计划需要受控机械臂动作，是否执行？ yes/no\nagentic> ").strip().lower()
            if answer in {"yes", "y", "是"}:
                confirmed = replace(flags, assume_yes=True)
                confirmed_result = await dispatch_text_with_progress(text, confirmed)
                print_result(confirmed_result, as_json=flags.json)


def print_result(result: dict[str, Any], *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        return
    print(f"task_id: {result.get('task_id', '')}")
    print(f"status: {result.get('status', '')}")
    print(f"success: {result.get('success')}")
    if result.get("selected_app_id"):
        print(f"selected_app: {result.get('selected_app_id')}")
    if result.get("error_code"):
        print(f"error_code: {result.get('error_code')}")
        print(f"message: {result.get('message', '')}")
    summary = dict(result.get("result_summary") or {})
    if summary.get("summary"):
        print(f"summary: {summary.get('summary')}")
    for path in summary.get("app_output_paths", []):
        print(f"app_output: {path}")
    for path in summary.get("raw_evidence_paths", []):
        print(f"raw_evidence: {path}")
    if result.get("task_log_path"):
        print(f"task_log: {result.get('task_log_path')}")


def _monitor_progress_blocking(stop_event: threading.Event, printer: "_ProgressPrinter") -> None:
    while not stop_event.is_set():
        printer.poll()
        stop_event.wait(0.5)


class _ProgressPrinter:
    def __init__(self, user_text: str) -> None:
        self.user_text = user_text
        self.started_unix = time.time()
        self.task_log_path = _task_log_path()
        self.sessions_root = _sessions_root()
        self.task_log_offset = self.task_log_path.stat().st_size if self.task_log_path.exists() else 0
        self.task_ids: set[str] = set()
        self.session_offsets: dict[Path, int] = {}
        self.printed: set[tuple[str, str, str]] = set()

    def poll(self) -> None:
        for record in self._read_task_records():
            self._handle_task_record(record)
        self._discover_live_sessions()
        for path in list(self.session_offsets):
            for record in self._read_session_records(path):
                self._handle_syscall_record(record)

    def _read_task_records(self) -> list[dict[str, Any]]:
        records, self.task_log_offset = _read_jsonl_since(self.task_log_path, self.task_log_offset)
        return records

    def _read_session_records(self, path: Path) -> list[dict[str, Any]]:
        records, self.session_offsets[path] = _read_jsonl_since(path, self.session_offsets.get(path, 0))
        return records

    def _handle_task_record(self, record: dict[str, Any]) -> None:
        task_id = str(record.get("task_id") or "")
        if not task_id:
            return
        if task_id not in self.task_ids and str(record.get("user_text") or "") != self.user_text:
            return
        self.task_ids.add(task_id)
        status = str(record.get("status") or "")
        selected_app = str(record.get("selected_app_id") or "")
        key = ("task", task_id, status)
        if key not in self.printed and status in {"planned", "running", "completed", "failed", "rejected"}:
            self.printed.add(key)
            if status == "planned":
                print(f"[计划] {task_id}: {selected_app or '未选择 app'}", flush=True)
            elif status == "running":
                print(f"[运行] {task_id}: {selected_app or 'app'} 正在执行", flush=True)
            elif status == "completed":
                print(f"[完成] {task_id}: 任务完成", flush=True)
            elif status == "failed":
                print(f"[失败] {task_id}: {record.get('error_code', '')} {record.get('reason', '')}".rstrip(), flush=True)
            elif status == "rejected":
                print(f"[拒绝] {task_id}: {record.get('error_code', '')} {record.get('reason', '')}".rstrip(), flush=True)
        for item in list(record.get("selected_agents") or []):
            if isinstance(item, dict):
                session_id = str(item.get("session_id") or "")
                if session_id:
                    self._add_session(session_id)
        refs = dict(record.get("detail_refs") or {})
        for raw_path in list(refs.get("app_session_paths") or []):
            session_id = Path(str(raw_path)).name
            if session_id:
                self._add_session(session_id)

    def _add_session(self, session_id: str) -> None:
        path = self.sessions_root / session_id / "syscalls.jsonl"
        if path not in self.session_offsets:
            self.session_offsets[path] = 0

    def _discover_live_sessions(self) -> None:
        if not self.sessions_root.exists():
            return
        try:
            session_files = list(self.sessions_root.glob("sess_*/session.json"))
        except OSError:
            return
        for session_file in session_files:
            try:
                session_mtime = session_file.stat().st_mtime
            except OSError:
                continue
            if session_mtime < self.started_unix - 1.0:
                continue
            try:
                data = json.loads(session_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if str(data.get("app_id") or "") == "agentic_dispatcher":
                continue
            task = dict(data.get("task") or {})
            task_text = str(task.get("text") or task.get("user_text") or "")
            parent_task_id = str(task.get("parent_task_id") or "")
            if task_text != self.user_text and parent_task_id not in self.task_ids:
                continue
            session_id = str(data.get("session_id") or session_file.parent.name)
            if session_id:
                self._add_session(session_id)

    def _handle_syscall_record(self, record: dict[str, Any]) -> None:
        syscall_id = str(record.get("syscall_id") or record.get("name") or "")
        status = str(record.get("status") or "")
        if not syscall_id or status not in {"executing", "done", "failed"}:
            return
        key = ("syscall", syscall_id, status)
        if key in self.printed:
            return
        self.printed.add(key)
        label = _progress_label(record)
        if status == "executing":
            print(f"[开始] {label}", flush=True)
        elif status == "done":
            detail = _progress_detail(record)
            print(f"[完成] {label}{(': ' + detail) if detail else ''}", flush=True)
        elif status == "failed":
            error_code = str(record.get("error_code") or _nested(record, ["result", "error_code"]) or "")
            reason = str(record.get("reason") or _nested(record, ["result", "reason"]) or "")
            print(f"[失败] {label}: {error_code} {reason}".rstrip(), flush=True)


def _task_log_path() -> Path:
    root = os.environ.get("AGENTIC_TASK_LOG_ROOT")
    if root:
        return Path(root).expanduser() / "task_log.jsonl"
    return Path(os.environ.get("AGENTIC_VAR", "/opt/agentic/var")).expanduser() / "tasks" / "task_log.jsonl"


def _sessions_root() -> Path:
    return Path(os.environ.get("AGENTIC_VAR", "/opt/agentic/var")).expanduser() / "sessions"


def _read_jsonl_since(path: Path, offset: int) -> tuple[list[dict[str, Any]], int]:
    if not path.exists():
        return [], offset
    try:
        with path.open("r", encoding="utf-8") as f:
            size = path.stat().st_size
            if offset > size:
                offset = 0
            f.seek(offset)
            text = f.read()
            new_offset = f.tell()
    except OSError:
        return [], offset
    records: list[dict[str, Any]] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            records.append(parsed)
    return records, new_offset


def _progress_label(record: dict[str, Any]) -> str:
    name = str(record.get("name") or record.get("skill_name") or "")
    labels = {
        "record_context": "记录任务上下文",
        "mount_storage": "挂载应用存储",
        "write_start_record": "写入开始记录",
        "robot.get_state": "检查机器人状态",
        "arm.get_state": "检查机械臂状态",
        "arm.move_named": "机械臂移动到预设姿态",
        "perception.center_color_block": "视觉对齐色块",
        "perception.detect_color_block": "识别色块和深度",
        "perception.capture_photo": "采集证据图像",
        "manipulation.pick_color_block": "执行抓取动作",
        "perception.verify_held_color_block": "验证夹持状态",
        "manipulation.place_color_block": "执行放置/保持动作",
        "report.say": "输出任务报告",
        "write_result_record": "写入结果记录",
    }
    return labels.get(name) or labels.get(str(record.get("skill_name") or "")) or name or "执行步骤"


def _progress_detail(record: dict[str, Any]) -> str:
    data = _nested(record, ["result", "data"])
    if not isinstance(data, dict):
        data = {}
    name = str(record.get("name") or record.get("skill_name") or "")
    if name == "arm.get_state":
        state = dict(data.get("state") or {})
        return f"readiness={state.get('readiness', '')}, gripper_ready={state.get('gripper_ready', '')}"
    if name == "robot.get_state":
        state = dict(data.get("state") or {})
        nested_state = dict(state.get("state") or {})
        return f"mode={state.get('mode', '')}, arm_backend_available={nested_state.get('arm_backend_available', '')}"
    if name == "arm.move_named":
        result = dict(data.get("result") or {})
        return f"{result.get('action_name', '')} {result.get('status', '')}".strip()
    if name == "perception.center_color_block":
        alignment = dict(data.get("alignment") or {})
        candidate = dict(alignment.get("candidate") or {})
        center = candidate.get("center_px", "")
        return f"centered={alignment.get('centered', '')}, center={center}"
    if name == "perception.detect_color_block":
        detection = dict(data.get("detection") or {})
        return f"{detection.get('color', '')} center={detection.get('center_px', '')}, depth={detection.get('depth_m', '')}m"
    if name == "perception.capture_photo":
        return str(data.get("image_path") or _nested(data, ["evidence", "image_path"]) or "")
    if name == "manipulation.pick_color_block":
        result = dict(data.get("result") or {})
        return f"strategy={result.get('execution_strategy', '')}, duration={result.get('duration_s', '')}s, lift={result.get('lift_position_m', '')}"
    if name == "perception.verify_held_color_block":
        verification = dict(data.get("verification") or {})
        return f"verified_held={data.get('verified_held', verification.get('verified_held', ''))}"
    if name == "manipulation.place_color_block":
        result = dict(data.get("result") or {})
        return f"target={result.get('place_target', '')}, released={result.get('released', '')}"
    if name == "report.say":
        return str(data.get("message") or "")
    return ""


def _nested(data: dict[str, Any], keys: list[str]) -> Any:
    current: Any = data
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _flags_from_args(args: argparse.Namespace) -> GatewayFlags:
    return GatewayFlags(
        real=True,
        json=bool(args.json),
        allow_arm_motion=bool(args.allow_arm_motion),
        assume_yes=bool(args.yes),
        show_plan=bool(args.show_plan),
        dry_run=bool(args.dry_run),
        no_llm=bool(args.no_llm),
        require_llm=bool(args.require_llm),
        forced_app_id=args.forced_app_id,
        tasks_limit=int(args.tasks_limit),
    )


@contextlib.contextmanager
def _operator_intervention_env(flags: GatewayFlags):
    keys = {
        "AGENTIC_OPERATOR_INTERVENTION_APPROVED",
        "AGENTIC_OPERATOR_INTERVENTION_SOURCE",
        "AGENTIC_REAL_ROBOT_ALLOW_ARM_MOTION",
        "AGENTIC_REAL_ROBOT_ALLOW_MANIPULATION",
    }
    previous = {key: os.environ.get(key) for key in keys}
    try:
        if flags.assume_yes:
            os.environ["AGENTIC_OPERATOR_INTERVENTION_APPROVED"] = "1"
            os.environ["AGENTIC_OPERATOR_INTERVENTION_SOURCE"] = "cli_yes_flag"
        if flags.allow_arm_motion:
            os.environ["AGENTIC_REAL_ROBOT_ALLOW_ARM_MOTION"] = "1"
            os.environ["AGENTIC_REAL_ROBOT_ALLOW_MANIPULATION"] = "1"
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _likely_needs_real_bridge(user_text: str, flags: GatewayFlags) -> bool:
    if flags.dry_run:
        return False
    text = user_text.lower()
    if any(token in user_text for token in ("最近任务", "上一个任务", "帮助")):
        return False
    if any(token in text for token in ("tasks", "last task", "help")):
        return False
    return True


def _install_color_block_command_llm(server: RuntimeServer, user_text: str, flags: GatewayFlags) -> None:
    color = _color_from_text(user_text)
    if color is None:
        return
    if str(flags.forced_app_id or "") != COLOR_BLOCK_APP_ID and not _looks_like_color_block_command(user_text):
        return
    server.llm_chat = _ColorBlockCommandLLM(
        user_text=user_text,
        color=color,
        place_target=_place_target_from_text(user_text),
    )


def _looks_like_color_block_command(user_text: str) -> bool:
    compact = "".join(user_text.lower().split())
    return (
        _contains_any(compact, ["红", "红色", "red", "绿", "绿色", "green", "蓝", "蓝色", "blue", "黄", "黄色", "yellow"])
        and _contains_any(compact, ["颜色块", "色块", "方块", "block", "cube"])
        and _contains_any(compact, ["夹", "夹起", "抓", "抓取", "拿", "拿起", "取", "pick", "grasp"])
    )


def _color_from_text(user_text: str) -> str | None:
    compact = "".join(user_text.lower().split())
    color_tokens = [
        ("green", ["绿", "绿色", "green"]),
        ("red", ["红", "红色", "red"]),
        ("blue", ["蓝", "蓝色", "blue"]),
        ("yellow", ["黄", "黄色", "yellow"]),
    ]
    for color, tokens in color_tokens:
        if _contains_any(compact, tokens):
            return color
    return None


def _place_target_from_text(user_text: str) -> str:
    compact = "".join(user_text.lower().split())
    if _contains_any(compact, ["放回", "放下", "放到", "放置", "桌面", "工作区", "workspace", "place", "putdown"]):
        return "workspace"
    return "hold_position"


def _contains_any(compact_text: str, tokens: list[str]) -> bool:
    return any(token.lower().replace(" ", "") in compact_text for token in tokens)


class _ColorBlockCommandLLM:
    """Deterministic Runtime-owned LLM facade for teaching color-block CLI demos."""

    def __init__(self, *, user_text: str, color: str, place_target: str) -> None:
        self.user_text = user_text
        self.color = color
        self.place_target = place_target

    def chat_json(self, *, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        if _is_dispatcher_prompt(system_prompt, user_prompt):
            return self._route_plan(user_prompt)
        return self._app_plan()

    def _route_plan(self, user_prompt: str) -> dict[str, Any]:
        try:
            prompt = json.loads(user_prompt)
        except json.JSONDecodeError:
            prompt = {}
        user_text = str(prompt.get("user_text") or self.user_text)
        return {
            "schema_version": "1.0",
            "task_id": str(prompt.get("required_task_id") or "task_color_block_command"),
            "route_plan_id": str(prompt.get("required_route_plan_id") or "plan_route_color_block_command"),
            "created_at": str(prompt.get("created_at") or _now_iso()),
            "user_text": user_text,
            "planner_mode": "llm",
            "intent": "color_block_grasp",
            "selected_app_id": COLOR_BLOCK_APP_ID,
            "route_reason": "deterministic Runtime color-block command planner",
            "risk_class": "named_motion",
            "requires_robot_motion": True,
            "needs_confirmation": True,
            "target": "workspace",
            "app_task_input": {"text": user_text},
            "preflight_checks": [],
            "fallback": {"used": True, "reason": "local deterministic teaching fallback"},
            "user_summary": self._summary(),
        }

    def _app_plan(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            "planner_mode": "llm",
            "target_color": self.color,
            "place_target": self.place_target,
            "requires_manipulation": True,
            "needs_confirmation": True,
            "steps": [
                "prepare_arm_pose",
                "center_color_block",
                "detect_color_block",
                "capture_evidence",
                "pick_color_block",
                "reset_arm_home_holding_gripper",
                "post_pick_verify",
                "place_color_block",
            ],
            "risk_class": "manipulation_real_hardware",
            "user_summary": self._summary(),
            "target": "workspace",
            "evidence_label": f"{self.color}_block_grasp",
            "timeout_s": 180,
        }

    def _summary(self) -> str:
        color = COLOR_ZH.get(self.color, self.color)
        if self.place_target == "workspace":
            return f"夹起{color}方块并放回工作区"
        return f"夹起{color}方块并保持夹住"


def _is_dispatcher_prompt(system_prompt: str, user_prompt: str) -> bool:
    return "selected_app_id" in user_prompt and "allowed_selected_app_ids" in user_prompt and "route_plan" in system_prompt.lower()


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _ensure_real_bridge_ready(flags: GatewayFlags) -> bool:
    if _bridge_services_ready(timeout_s=8):
        return True
    if not BRIDGE_SCRIPT.exists():
        return False
    if not _external_bridge_running():
        BRIDGE_LOG.parent.mkdir(parents=True, exist_ok=True)
        with BRIDGE_LOG.open("ab") as log:
            subprocess.Popen([str(BRIDGE_SCRIPT)], stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        if not flags.json:
            print(f"AgenticOS bridge 未运行，已自动启动，日志: {BRIDGE_LOG}")
    deadline = time.monotonic() + 45.0
    while time.monotonic() < deadline:
        if _bridge_services_ready(timeout_s=3):
            return True
        time.sleep(0.5)
    return False


def _external_bridge_running() -> bool:
    try:
        result = subprocess.run(
            ["pgrep", "-f", BRIDGE_PROCESS_PATTERN],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and bool(result.stdout.strip())


def _bridge_services_ready(timeout_s: int) -> bool:
    commands = (
        ["ros2", "service", "list", "-t", "--no-daemon"],
        ["ros2", "service", "list", "-t"],
        ["ros2", "service", "list", "--no-daemon"],
        ["ros2", "service", "list"],
    )
    for command in commands:
        try:
            result = subprocess.run(
                command,
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=timeout_s,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired):
            continue
        if result.returncode != 0:
            continue
        services = {_service_name_from_line(line) for line in result.stdout.splitlines() if line.strip()}
        if REQUIRED_BRIDGE_SERVICES.issubset(services):
            return True
    return False


def _service_name_from_line(line: str) -> str:
    return line.split("[", 1)[0].strip()


if __name__ == "__main__":
    raise SystemExit(main())

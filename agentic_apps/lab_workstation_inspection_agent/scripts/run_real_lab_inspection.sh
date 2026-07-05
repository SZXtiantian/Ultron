#!/usr/bin/env bash
set -euo pipefail

APP_DIR="/home/ubuntu/agentic_ws/src/lab_workstation_inspection_agent"
MAP_FILE="${APP_DIR}/maps/map_01_clean_v3.yaml"
PLACES_FILE="${APP_DIR}/maps/map_01_clean_v3_places.yaml"
TARGETS="${1:-all}"

if [[ "${AGENTIC_REAL_ROBOT_APPROVED:-}" != "1" ]]; then
  cat >&2 <<'EOF'
Refusing to start real robot inspection.

Set AGENTIC_REAL_ROBOT_APPROVED=1 only after the operator has explicitly approved
this real-machine run and the lab area is ready.
EOF
  exit 2
fi

set +u
source /opt/ros/humble/setup.bash
source /home/ubuntu/agentic_ws/install/setup.bash
set -u

test -f "${MAP_FILE}"
test -f "${PLACES_FILE}"

SERVICES="$(ros2 service list)"
grep -Fxq "/agentic/robot/get_state" <<<"${SERVICES}"
grep -Fxq "/agentic/world/resolve_place" <<<"${SERVICES}"

export LAB_WORKSTATION_MAP_FILE="${MAP_FILE}"
export LAB_WORKSTATION_PLACES_FILE="${PLACES_FILE}"
export AGENTIC_RUNTIME_SRC="/home/ubuntu/agentic_ws/src/agentic_runtime_src"
export AGENTIC_SKILLS="${AGENTIC_RUNTIME_SRC}/skills"
export AGENTIC_RUNTIME_CONFIG="${AGENTIC_RUNTIME_CONFIG:-${AGENTIC_RUNTIME_SRC}/configs/agentic_robot.yaml}"
export AGENTIC_APP_ROOT="/home/ubuntu/agentic_ws/src"

python - <<'PY' "${TARGETS}" "${RETURN_TO:-门口}"
import asyncio
import json
import os
import sys

from agentic_runtime.app_manager import AppManager
from agentic_runtime.server import RuntimeServer


async def main() -> None:
    targets = sys.argv[1]
    return_to = sys.argv[2] or None
    server = RuntimeServer.create(mock=False)
    manager = AppManager(server.config.app_root, server.executor)
    result = await manager.run_app(
        "lab_workstation_inspection_agent",
        targets=targets,
        return_to=return_to,
        route_mode=os.environ.get("ROUTE_MODE", "llm_semantic"),
        cost_model="occupancy_grid_astar",
        speed_profile="workstation_slow",
        user_instruction=targets,
        llm_fallback_route_mode=os.environ.get("LLM_FALLBACK_ROUTE_MODE", "global_shortest"),
    )
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))


asyncio.run(main())
PY

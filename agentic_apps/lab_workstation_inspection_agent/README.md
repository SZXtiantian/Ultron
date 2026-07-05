# Lab Workstation Inspection Agent

This Agentic App exposes one App-owned orchestration skill:

```text
lab_workstation.inspect
```

`main.py` is a thin entrypoint that calls the App skill. The App skill plans a full workstation route from the robot's current Runtime-reported pose, then calls system skills for movement, inspection, memory, human confirmation, stop, and reporting.

The default route mode is now `llm_semantic`:

```text
natural instruction / targets
  -> ctx.llm.chat_json() proposes ordered_targets
  -> App validates the order against requested workstation names
  -> occupancy-grid A* computes obstacle-aware leg costs with 0.2 m inflation
  -> ctx.robot.navigate_to(place) executes each semantic target through Runtime
```

The LLM only decides the semantic visit order. It never controls realtime motion, reads robot topics, publishes velocity, or calls the navigation stack. If the LLM is unavailable or returns an invalid order, `llm_fallback_route_mode=global_shortest` falls back to the deterministic obstacle-aware planner. Set `LLM_FALLBACK_ROUTE_MODE=none` during debugging if LLM planning must be mandatory.

The App does not import ROS2 libraries, publish velocity commands, subscribe to robot topics, or call the navigation stack directly. Realtime obstacle avoidance is handled below the App by the navigation stack through the AgenticOS bridge. If navigation fails because the route becomes blocked or otherwise unavailable, the App skill obtains the latest robot pose and replans the remaining semantic route.

## Assets

The App keeps its own map assets under `maps/`:

```text
maps/map_01_clean_v3.yaml
maps/map_01_clean_v3.pgm
maps/map_01_clean_v3_places.yaml
maps/map_01_clean_v3_places_latest_preview.png
maps/map_01_clean_v3_places_before_footprint_20260701_013916.yaml
```

## Real Run

Do not run this on the real robot without explicit operator approval.

```bash
AGENTIC_REAL_ROBOT_APPROVED=1 scripts/run_real_lab_inspection.sh "工位1"
```

Full route:

```bash
AGENTIC_REAL_ROBOT_APPROVED=1 RETURN_TO="门口" scripts/run_real_lab_inspection.sh "all"
```

LLM route mode can be controlled without editing code:

```bash
ROUTE_MODE=llm_semantic LLM_FALLBACK_ROUTE_MODE=global_shortest \
  AGENTIC_REAL_ROBOT_APPROVED=1 scripts/run_real_lab_inspection.sh "巡检1，2，3，4，5号工位"
```

The approval variable is intentionally required so an offline build or test
cannot accidentally start a real navigation task.

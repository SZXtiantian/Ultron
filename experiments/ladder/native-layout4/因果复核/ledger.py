"""Reconcile each device receipt and model turn with the archived native graph."""
import csv
import json
from pathlib import Path
from zipfile import ZipFile

root = Path(__file__).resolve().parent
with ZipFile(root.parent / "L3-layout4.zip") as z:
    trace = json.loads(z.read("execution/trace.json"))
    devices = [row for row in map(json.loads, z.read("episode/device.jsonl").splitlines())
               if row["after"] > row["before"]]
    meta = json.loads(z.read("completed.json"))
    import yaml
    final_step = yaml.safe_load(z.read("episode/episode_log.yaml"))[0]["num_steps"]

ops = sorted(trace["operations"], key=lambda op: op["created_at"])
commands = [op for op in ops if op["capability"] in ("robot.move_tip", "robot.set_gripper")]
assert len(devices) + 1 == len(commands)
rows = []
step = 0
for cmd, dev in zip(commands, devices):
    assert cmd["capability"] == "robot." + dev["op"] and dev["before"] == step
    assert cmd["state"] == "succeeded"
    for field in ("target_position_m", "target_opening", "steps_used"):
        assert cmd["result"].get(field) == dev["result"].get(field)
    step = dev["after"]
    rows.append([cmd["owner"]["graph_revision"], cmd["id"], cmd["capability"], dev["before"], step,
                 step - dev["before"], "device receipt", cmd["params"]])
final = commands[-1]
assert step == 195 and final_step == 200 and final["error"]["code"] == "device_offline"
rows.append([final["owner"]["graph_revision"], final["id"], final["capability"], step, final_step,
             final_step - step, "episode limit and video; final command has no completion receipt", final["params"]])
with (root/"physical-steps.csv").open("w", newline="", encoding="utf-8-sig") as f:
    out = csv.writer(f)
    out.writerow(["policy_revision","operation_id","operation","from_step","to_step","step_cost","evidence","parameters"])
    out.writerows(rows)

turns = {}
for op in ops:
    if op["capability"] != "llm.chat":
        continue
    content = json.loads(op["result"]["content"])
    key = op["owner"]["agent_turn_id"]
    turns[key] = dict(turn=key, operation_id=op["id"], action=content["action"], model_s=op["running_s"],
                      submitted_revision=None, response_error=None)
current = None
revision = 0
for event in trace["events"]:
    payload = event["payload"]
    if event["event"] == "model.input":
        current = payload["owner"]["agent_turn_id"]
    elif event["event"] == "graph.committed":
        revision += 1
        turns[current]["submitted_revision"] = revision
    elif event["event"] == "agent.feedback":
        content = payload["content"]
        feedback = json.loads(content[0]["text"] if isinstance(content,list) else content)
        if isinstance(feedback,dict):
            turns[current]["response_error"] = feedback.get("error")
            snapshot = feedback.get("snapshot") or {}
            if snapshot.get("errors"):
                turns[current]["node_errors"] = snapshot["errors"]
(root/"model-turns.json").write_text(json.dumps(list(turns.values()),ensure_ascii=False,indent=2), encoding="utf-8")
assert sum(r[5] for r in rows) == final_step
assert revision == 9 and len(turns) == meta["metrics"]["model_calls"]

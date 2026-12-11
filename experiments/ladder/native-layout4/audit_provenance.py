"""Audit archived policy sources against earlier Planning Agent model replies."""
import argparse
import csv
import hashlib
import json
import re
from pathlib import Path
from zipfile import ZipFile


def source_hash(source):
    return hashlib.sha256(source.encode("utf-8")).hexdigest()


def policy_decision(content):
    text = content.strip()
    fence = re.fullmatch(r"```(?:json)?\s*\n(.*?)\n```", text, re.S | re.I)
    try:
        decision = json.loads(fence.group(1) if fence else text)
    except ValueError:
        return None
    if isinstance(decision, dict):
        action = decision.get("action", decision.get("type"))
        if str(action).upper() in {"POLICY_SUBMIT", "POLICY_REVISE"}:
            return decision.get("source")
    return None


def audit(path):
    with ZipFile(path) as archive:
        trace = json.loads(archive.read("execution/trace.json"))
        result = json.loads(archive.read("completed.json"))
        ops = {op["id"]: op for op in trace["operations"]}
        by_source = {}
        events = sorted(trace["events"], key=lambda item: item["sequence"])
        for event in events:
            payload = event["payload"]
            if event["event"] == "model.output":
                op = ops.get(payload["operation_id"])
                if (not op or op["capability"] != "llm.chat" or op["state"] != "succeeded"
                        or op["owner"].get("origin") != "agent"
                        or op["owner"].get("call_id") != f"turn-{op['owner'].get('agent_turn_id')}"):
                    continue
                source = policy_decision((payload.get("reply") or {}).get("content", ""))
                if isinstance(source, str):
                    by_source.setdefault(source, []).append(op)
        # The callback that persists model.output may run just after graph.committed.
        # The model Operation's finish timestamp records when the result was available.
        revisions = []
        for event in events:
            if event["event"] == "graph.committed":
                payload = event["payload"]
                index = len(revisions) + 1
                source = payload["source"]
                saved = archive.read(f"execution/policy-{index}.py").decode()
                candidates = by_source.get(source, [])
                match = max((op for op in candidates if op["finished_at"] <= event["time"]),
                            key=lambda op: op["finished_at"], default=None)
                if match:
                    candidates.remove(match)
                revisions.append(dict(revision=index, source_sha256=source_hash(source),
                                      archived_source_matches=saved == source,
                                      model_operation=match["id"] if match else None))
        first = min(ops.values(), key=lambda op: op["created_at"], default={})
        last = max(ops.values(), key=lambda op: op["created_at"], default={})
        last_result = last.get("result") if isinstance(last.get("result"), dict) else {}
        close_started = any(op["capability"] == "robot.set_gripper" and op.get("started_at") is not None
                            and op.get("params", {}).get("opening") == 0 for op in ops.values())
        matched = sum(bool(rev["model_operation"] and rev["archived_source_matches"]) for rev in revisions)
        first_is_planner = first.get("capability") == "llm.chat" and first["owner"].get("origin") == "agent"
        if result["agent"]["state"] == "controlled_diagnostic":
            level = "L2"
        elif first_is_planner and matched == len(revisions):
            level = "L3"
        else:
            level = "review"
        official = result.get("official", {})
        return dict(group=path.parent.name, case=path.stem, level=level, first_operation=first.get("capability"),
                    task=trace["acb"].get("original_goal"), acb_id=trace["acb"]["acb_id"],
                    status=trace["acb"]["status"], revisions=len(revisions), matched=matched,
                    close_started=close_started, last_submitted=last.get("capability"),
                    last_state=last.get("state"), last_reason=last_result.get("reason",""),
                    official_task=official.get("success"), official_subgoals=official.get("goal_progress"),
                    policy_provenance=revisions)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    records = [audit(path) for root in args.archives for path in
               (sorted(root.rglob("*.zip")) if root.is_dir() else [root])]
    (args.out / "policy-provenance.json").write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    with (args.out / "episodes.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=[k for k in records[0] if k != "policy_provenance"], extrasaction="ignore")
        writer.writeheader()
        writer.writerows(records)

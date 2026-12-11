"""Replay archived native DAGs with injected successful primitives and versioned scene observations."""
import argparse
import asyncio
import json
from pathlib import Path
from zipfile import ZipFile

from agentic.kernel.taskgraph import TaskGraph


async def replay(graph, candidate, held):
    version = 0
    frames = {}
    calls = []

    async def dispatch(node_id, node, params):
        nonlocal version
        cap = node["capability_id"]
        calls.append(dict(node=node_id, capability=cap, scene_version=version))
        if cap in {"robot.set_gripper", "robot.move_tip"}:
            version += 1
            return dict(target_reached=True, command_completed=True)
        if cap == "robot.snapshot":
            ref = f"image-{len(frames)}"
            frames[ref] = version
            return dict(artifact_id=ref)
        if cap == "evidence.verify":
            status = held if params["effect"] == "payload_held" else "PASS"
            calls[-1].update(effect=params["effect"], status=status)
            return dict(status=status, effect=params["effect"], target=params["target"])
        observed = frames[params["before"]]
        calls[-1]["input_scene_version"] = observed
        if observed != version:
            return dict(status="UNKNOWN", reason="scene_changed_since_observation")
        if cap == "perception.locate":
            name = params.get("target", {}).get("name", "tracked-item")
            return dict(status="PASS", instance_id=name + "-instance", object_id=name + "-object")
        if cap == "grasp.plan":
            return dict(status="PASS", candidates=[candidate])
        if cap == "placement.plan":
            return dict(status="PASS", approach_m=[0, 0, 0], release_m=[0, 0, 0],
                        retreat_m=[0, 0, 0], yaw_rad=0, pitch_rad=0)
        raise AssertionError(f"Unexpected call: {cap}")

    runner = TaskGraph(graph)
    result = await runner.run(dispatch, lambda _: None)
    assert not runner.errors, runner.errors
    return dict(result=result, calls=calls)


async def probe(archive):
    with ZipFile(archive) as z:
        graphs = [json.loads(z.read(f"execution/dag-{rev}.json")) for rev in (1, 2)]
        ops = json.loads(z.read("execution/trace.json"))["operations"]
        candidate = next(op["result"]["candidates"][0] for op in ops if op["capability"] == "grasp.plan")
    original = await replay(graphs[0], candidate, "PASS")
    retry = await replay(graphs[1], candidate, "PASS")
    empty = await replay(graphs[1], candidate, "FAIL")
    assert original["result"]["effect"] == "supported_by" and original["result"]["status"] == "PASS"
    assert retry["result"] == dict(status="UNKNOWN", reason="scene_changed_since_observation")
    assert retry["calls"][-1]["capability"] == "perception.locate"
    assert empty["result"]["status"] == "FAIL" and empty["calls"][-1]["capability"] == "evidence.verify"
    return dict(simulation=False, inputs="Injected operation results; no model or device calls",
                first_policy=original, retry_policy=retry, retry_with_empty_grasp=empty)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(asyncio.run(probe(args.archive)), indent=2), encoding="utf-8")

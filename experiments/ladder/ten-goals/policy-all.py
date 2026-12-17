async def main(sdk, apps):
    plate_id = "f4cd78cb1f3b541d81aacefe12faf0a6"
    sources = [
        "199495406c9e53b8b516663ba923796a",
        "5bdb6313d84657e2b3a816275f54a460",
        "5b169acf14e15ac4a9e2312275095793",
        "e3ebccb0b4405edbb7acb01e94e5fa44",
        "f2320d3ac64f52c48cebeb99e2f9d861",
        "6d219813eb135a519926a68f9e29a541",
        "c28240a10a9d5a59a7a23823fd01fe6d",
        "f331f06e98a0531b8d24611751b6117a",
        "467e2651b53b51c3bf26401bd4b60216",
        "95ddd1b7f60554b1873eba02b3816e79",
    ]
    done = []
    skipped = []
    for sid in sources:
        r = await sdk.grasp.plan(object_id=sid, destination_object_id=plate_id)
        if r.get("status") != "PASS":
            skipped.append(sid)
        else:
            p = r["operation_plan"]
            if p.get("approach_via"):
                v = p["approach_via"]
                m = await sdk.robot.move_tip(position_m=v["position_m"], orientation_xyzw=v["orientation_xyzw"], speed_scale=v["speed_scale"])
                if not m.get("target_reached"):
                    return {"stage": "via", "blocked": sid, "done": done}
            a = p["approach"]
            m = await sdk.robot.move_tip(position_m=a["position_m"], orientation_xyzw=a["orientation_xyzw"], speed_scale=a["speed_scale"])
            if not m.get("target_reached"):
                return {"stage": "approach", "blocked": sid, "done": done}
            c = p["contact"]
            m = await sdk.robot.move_tip(position_m=c["position_m"], orientation_xyzw=c["orientation_xyzw"], speed_scale=c["speed_scale"])
            if not m.get("command_completed"):
                return {"stage": "contact", "blocked": sid, "done": done}
            await sdk.robot.snapshot()
            cl = await sdk.robot.set_gripper(opening=0.0, settle_steps=p["close_steps"])
            await sdk.robot.snapshot()
            if not cl.get("command_completed"):
                return {"stage": "close", "blocked": sid, "done": done}
            p = cl.get("refreshed_plan") or p
            i = p["inspection"]
            await sdk.robot.move_tip(position_m=i["position_m"], orientation_xyzw=i["orientation_xyzw"], speed_scale=i["speed_scale"])
            h = await sdk.evidence.verify(effect="payload_held", object_id=sid)
            if h.get("status") == "FAIL":
                return {"stage": "held", "blocked": sid, "done": done}
            missed = False
            reached = False
            if p.get("clearance"):
                k = p["clearance"]
                m = await sdk.robot.move_tip(position_m=k["position_m"], orientation_xyzw=k["orientation_xyzw"], speed_scale=k["speed_scale"])
                if not m.get("target_reached"):
                    if m.get("command_completed"):
                        missed = True
                    else:
                        return {"stage": "clearance", "blocked": sid, "done": done}
            if not missed:
                t = p["transit"]
                m = await sdk.robot.move_tip(position_m=t["position_m"], orientation_xyzw=t["orientation_xyzw"], speed_scale=t["speed_scale"])
                if m.get("target_reached"):
                    reached = True
                elif m.get("command_completed"):
                    missed = True
                else:
                    return {"stage": "transit", "blocked": sid, "done": done}
            op = None
            if p.get("place_on_support"):
                if not reached:
                    return {"stage": "transit_missed", "blocked": sid, "done": done}
                low = p["release"]
                down = await sdk.robot.move_tip(position_m=low["position_m"], orientation_xyzw=low["orientation_xyzw"], speed_scale=low["speed_scale"])
                if not down.get("target_reached"):
                    return {"stage": "set_down_missed", "blocked": sid, "done": done}
            if reached:
                op = await sdk.robot.set_gripper(opening=1.0, settle_steps=p["open_steps"])
                if not op.get("target_reached"):
                    return {"stage": "open", "blocked": sid, "done": done}
            if missed:
                cur = await sdk.robot.snapshot()
                pl = await sdk.placement.plan(before=cur["artifact_id"], instance_id=sid, destination_id=plate_id)
                chk = pl.get("plate_check") or {}
                ov = chk.get("overlap") or 0.0
                if pl.get("status") == "PASS" and pl.get("reason") == "plate_open" and chk.get("area_ok") and ov >= 0.80:
                    op = await sdk.robot.set_gripper(opening=1.0, settle_steps=p["open_steps"])
                else:
                    return {"stage": "missed", "blocked": sid, "done": done}
            rt = None
            if op:
                rt = op.get("plate_retreat")
            if rt:
                await sdk.robot.move_tip(position_m=rt["position_m"], orientation_xyzw=rt["orientation_xyzw"], speed_scale=rt["speed_scale"])
            f = await sdk.robot.snapshot()
            s = await sdk.evidence.verify(effect="supported_by", object_id=sid, destination_object_id=plate_id, artifact_id=f["artifact_id"])
            if s.get("status") != "PASS":
                return {"stage": "supported", "blocked": sid, "done": done}
            done.append(sid)
    return {"done":done,"skipped":skipped}

async def main(sdk, apps):
    snap = await sdk.robot.snapshot()
    art = snap["artifact_id"]
    spoon = await sdk.perception.locate(before=art, target={"name":"spoon","pixel":[250,290],"bounds":[195,200,335,375]})
    plate = await sdk.perception.locate(before=art, target={"name":"plate","pixel":[255,115],"bounds":[185,50,345,175]})
    carrot = await sdk.perception.locate(before=art, target={"name":"carrot","pixel":[240,140],"bounds":[195,105,300,180]})
    if spoon["status"] != "PASS":
        return {"stage":"spoon_locate_failed","spoon":spoon,"artifact":art}
    gp = await sdk.grasp.plan(before=art, instance_id=spoon["instance_id"], top_k=3)
    if gp["status"] != "PASS":
        return {"stage":"plan_failed","grasp":gp,"artifact":art}
    c = gp["candidates"][0]
    sori = c["orientation_xyzw"]
    a1 = await sdk.robot.move_tip(position_m=c["approach_m"], orientation_xyzw=sori, speed_scale=0.5)
    a2 = await sdk.robot.move_tip(position_m=c["position_m"], orientation_xyzw=sori, speed_scale=0.3)
    g = await sdk.robot.set_gripper(opening=0.0, settle_steps=7)
    lift = await sdk.robot.move_tip(position_m=c["inspection_m"], orientation_xyzw=sori, speed_scale=0.3)
    gs = await sdk.robot.gripper_state()
    snap1 = await sdk.robot.snapshot()
    vhold = await sdk.evidence.verify(artifact_id=snap1["artifact_id"], effect="payload_held", target="spoon", instance_id=spoon["instance_id"], methods=["sensor","geometry"])
    if vhold["status"] != "PASS" and gs["opening"] < 0.012:
        op0 = await sdk.robot.set_gripper(opening=1.0, settle_steps=7)
        return {"stage":"hold_unconfirmed","grip_opening":gs["opening"],"hold":vhold,"artifact":snap1["artifact_id"]}
    if plate["status"] == "PASS":
        px = plate["center_m"][0]
        py = plate["center_m"][1]
    else:
        px = carrot["center_m"][0] - 0.045
        py = carrot["center_m"][1] + 0.045
    t1 = await sdk.robot.move_tip(position_m=[px, py, 0.14], orientation_xyzw=sori, speed_scale=0.5)
    t2 = await sdk.robot.move_tip(position_m=[px, py, 0.055], orientation_xyzw=sori, speed_scale=0.3)
    op = await sdk.robot.set_gripper(opening=1.0, settle_steps=7)
    rt = await sdk.robot.move_tip(position_m=[px, py, 0.16], orientation_xyzw=sori, speed_scale=0.4)
    snap2 = await sdk.robot.snapshot()
    art2 = snap2["artifact_id"]
    spoon_after = await sdk.perception.locate(before=art2, target={"name":"spoon","pixel":[255,175],"bounds":[195,95,345,280]})
    plate_after = await sdk.perception.locate(before=art2, target={"name":"plate","pixel":[255,115],"bounds":[185,50,345,180]})
    return {"stage":"placed","grip_opening":gs["opening"],"hold":vhold["status"],"hold_method":vhold.get("checks"),"plate_locate":plate["status"],"place_xy":[px, py],"release":op["opening"],"retreat_z":rt.get("target_reached"),"final_artifact":art2,"spoon_after":spoon_after,"plate_after":plate_after,"spoon_instance":spoon["instance_id"],"lift_artifact":snap1["artifact_id"]}

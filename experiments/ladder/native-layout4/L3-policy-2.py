async def main(sdk, apps):
    carrot_id = "5b25da734f8e4a5a94562eaf23b9c37e"
    plate_id = "9687fdc6d9644d9696271747c5aa07bd"
    binding_id = "fbcdfe80da4945c7bec564daa62e1758"
    ori = [0.9257851729557443, 0.038335838719510296, 0.3499082700102669, 0.13789988971495407]
    approach = [0.25884914729633474, 0.006039811086420169, 0.07630670520989408]
    contact = [0.3082331124309554, -0.011097938779230963, 0.022524525258226298]
    insp = [0.3082331124309554, -0.011097938779230963, 0.0975245252582263]
    a = await sdk.robot.move_tip(position_m=approach, orientation_xyzw=ori, speed_scale=0.6)
    c = await sdk.robot.move_tip(position_m=contact, orientation_xyzw=ori, speed_scale=0.3)
    g = await sdk.robot.set_gripper(opening=0.0, settle_steps=7)
    lift = await sdk.robot.move_tip(position_m=insp, orientation_xyzw=ori, speed_scale=0.3)
    snap = await sdk.robot.snapshot()
    ver = await sdk.evidence.verify(artifact_id=snap["artifact_id"], effect="payload_held", target="carrot", instance_id=carrot_id, binding_operation_id=binding_id, methods=["sensor", "geometry"])
    if ver["status"] != "PASS":
        o = await sdk.robot.set_gripper(opening=1.0, settle_steps=7)
        up = await sdk.robot.move_tip(position_m=insp, orientation_xyzw=ori, speed_scale=0.3)
        return {"stage": "carrot_payload_check_failed", "verify": ver, "released": o, "retreat": up}
    snap2 = await sdk.robot.snapshot()
    pp = await sdk.placement.plan(before=snap2["artifact_id"], instance_id=carrot_id, object_frame=carrot_id, destination_id=plate_id, yaw_rad=0.0)
    if pp["status"] != "PASS":
        return {"stage": "carrot_placement_plan_failed", "verify": ver, "place": pp}
    pre = await sdk.robot.move_tip(position_m=pp["approach_m"], orientation_xyzw=ori, speed_scale=0.5)
    rel = await sdk.robot.move_tip(position_m=pp["release_m"], orientation_xyzw=ori, speed_scale=0.2)
    op = await sdk.robot.set_gripper(opening=1.0, settle_steps=7)
    ret = await sdk.robot.move_tip(position_m=pp["retreat_m"], orientation_xyzw=ori, speed_scale=0.4)
    snap3 = await sdk.robot.snapshot()
    v2 = await sdk.evidence.verify(artifact_id=snap3["artifact_id"], effect="supported_by", target="carrot", instance_id=carrot_id, destination_id=plate_id, methods=["geometry"])
    return {"stage": "carrot_done", "payload_verify": ver, "place_plan": pp, "release": op, "carrot_on_plate": v2, "snapshot": snap3["artifact_id"]}

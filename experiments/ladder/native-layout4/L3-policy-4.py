async def main(sdk, apps):
    ori = [0.9257851729557443, 0.038335838719510296, 0.3499082700102669, 0.13789988971495407]
    carrot_id = "5b25da734f8e4a5a94562eaf23b9c37e"
    plate_id = "9687fdc6d9644d9696271747c5aa07bd"
    down = await sdk.robot.move_tip(position_m=[0.42, 0.145, 0.055], orientation_xyzw=ori, speed_scale=0.3)
    rel = await sdk.robot.set_gripper(opening=1.0, settle_steps=7)
    ret = await sdk.robot.move_tip(position_m=[0.40, 0.15, 0.17], orientation_xyzw=ori, speed_scale=0.4)
    snap1 = await sdk.robot.snapshot()
    v1 = await sdk.evidence.verify(artifact_id=snap1["artifact_id"], effect="supported_by", target="carrot", instance_id=carrot_id, destination_id=plate_id, methods=["geometry", "sensor"])
    if v1["status"] != "PASS":
        return {"stage": "carrot_release_check_failed", "down": down["target_reached"], "retreat": ret["target_reached"], "carrot_on_plate": v1, "artifact": snap1["artifact_id"]}
    snap2 = await sdk.robot.snapshot()
    art2 = snap2["artifact_id"]
    spoon = await sdk.perception.locate(before=art2, target={"name":"spoon","pixel":[280,272],"bounds":[225,190,335,305]}, object_id="a3b41c6a4b3742d7b03eabc1287e65a4")
    if spoon["status"] != "PASS":
        return {"stage": "spoon_locate_failed", "carrot_on_plate": v1, "spoon": spoon}
    gp = await sdk.grasp.plan(before=art2, instance_id=spoon["instance_id"], top_k=3)
    if gp["status"] != "PASS":
        return {"stage": "spoon_grasp_plan_failed", "carrot_on_plate": v1, "grasp": gp}
    sori = gp["orientation_xyzw"]
    a1 = await sdk.robot.move_tip(position_m=gp["approach_m"], orientation_xyzw=sori, speed_scale=0.5)
    a2 = await sdk.robot.move_tip(position_m=gp["position_m"], orientation_xyzw=sori, speed_scale=0.3)
    g = await sdk.robot.set_gripper(opening=0.0, settle_steps=7)
    lift = await sdk.robot.move_tip(position_m=gp["inspection_m"], orientation_xyzw=sori, speed_scale=0.3)
    snap3 = await sdk.robot.snapshot()
    v2 = await sdk.evidence.verify(artifact_id=snap3["artifact_id"], effect="payload_held", target="spoon", instance_id=spoon["instance_id"], methods=["sensor", "geometry"])
    if v2["status"] != "PASS":
        r = await sdk.robot.set_gripper(opening=1.0, settle_steps=7)
        up = await sdk.robot.move_tip(position_m=gp["inspection_m"], orientation_xyzw=sori, speed_scale=0.3)
        return {"stage": "spoon_payload_check_failed", "carrot_on_plate": v1, "spoon_verify": v2, "artifact": snap3["artifact_id"]}
    c1 = await sdk.robot.move_tip(position_m=[0.445, 0.185, 0.12], orientation_xyzw=sori, speed_scale=0.5)
    c2 = await sdk.robot.move_tip(position_m=[0.445, 0.185, 0.055], orientation_xyzw=sori, speed_scale=0.3)
    op = await sdk.robot.set_gripper(opening=1.0, settle_steps=7)
    rt = await sdk.robot.move_tip(position_m=[0.40, 0.19, 0.17], orientation_xyzw=sori, speed_scale=0.4)
    snap4 = await sdk.robot.snapshot()
    v3 = await sdk.evidence.verify(artifact_id=snap4["artifact_id"], effect="supported_by", target="spoon", instance_id=spoon["instance_id"], destination_id=plate_id, methods=["geometry", "sensor"])
    return {"stage": "both_attempted", "carrot_on_plate": v1, "spoon_held": v2, "spoon_on_plate": v3, "final_artifact": snap4["artifact_id"], "carrot_artifact": snap1["artifact_id"]}

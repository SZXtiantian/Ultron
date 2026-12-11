"""Append only to the isolated LADDER device fixture. Run the upstream GPT-Policy controller."""
import importlib.util
import sys

OriginalDevice = Device


class Device(OriginalDevice):
    def __init__(self, arm, out, root):
        super().__init__(arm, out, root)
        spec = json.loads((root.parent / "benchmark-paths.json").read_text())
        sys.path.insert(0, spec["geometry_src"])
        module = importlib.util.spec_from_file_location("upstream_gpt_host", spec["host"])
        host = importlib.util.module_from_spec(module)
        module.loader.exec_module(host)
        config = host.HostConfig(**spec["config"])
        self.upstream = host.SimRobot(config, lambda: arm._episode.observation, self.act)
        self.travel = []

    def act(self, action):
        pose = np.eye(4)
        pose[:3, 3] = action.arm_action.translation
        pose[:3, :3] = action.arm_action.rotation
        self.arm.step(pose, action.gripper_action)
        self.travel.append(float(self.arm.observation["gripper"]))

    def call(self, name, args):
        step = self.arm.observation["step"]
        if step < 95 or name not in ("move_tip", "set_gripper"):
            return super().call(name, args)
        if name == "set_gripper":
            self.travel = [float(self.arm.observation["gripper"])]
            self.upstream.execute("set_gripper", {"gripper": args["opening"]})
            opening = self.upstream.state()["gripper_normalized"]
            return dict(backend="ladder", simulated=True, opening=opening, acquired_at=time.time(),
                        command_completed=True, target_opening=args["opening"],
                        stable=len(self.travel)>3 and abs(self.travel[-1]-self.travel[-4])<.005,
                        steps_used=self.arm.observation["step"] - step, target_reached=abs(opening-args["opening"]) < .05)
        target = np.asarray(args["position_m"])
        flange = Rotation.from_quat(args["orientation_xyzw"])
        tool = flange.as_matrix() @ self.upstream._flange_to_tool
        start = time.monotonic()
        self.upstream.execute("move_to", {"target":{"pose_xyzquat":[*target,*Rotation.from_matrix(tool).as_quat()]}})
        actual, rot = self.measured()
        distance = float(np.linalg.norm(actual-target))
        angle = float((rot.inv()*flange).magnitude())
        reached = distance < .005 and angle < .1
        return dict(simulated=True, frame_id="base", position_m=actual.tolist(), orientation_xyzw=rot.as_quat().tolist(),
                    target_reached=reached, command_completed=True, command_may_have_been_sent=True,
                    target_position_m=target.tolist(), translation_error_m=distance, rotation_error_rad=angle,
                    steps_used=self.arm.observation["step"]-step, elapsed_s=time.monotonic()-start,
                    termination_reason="reached" if reached else "stalled")

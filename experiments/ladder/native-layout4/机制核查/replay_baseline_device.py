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
        self.parts=[]
        drive=self.upstream._drive_to
        def record(target,settle,cap):
            start=self.arm.observation["step"]
            count=drive(target,settle,cap)
            self.parts.append(dict(start=start,end=self.arm.observation["step"],steps=count))
            return count
        self.upstream._drive_to=record

    def act(self, action):
        pose = np.eye(4)
        pose[:3, 3] = action.arm_action.translation
        pose[:3, :3] = action.arm_action.rotation
        self.arm.step(pose, action.gripper_action)
        self.travel.append(float(self.arm.observation["gripper"]))



class LadderHardware:
    """Independent replay of public archived GPT-Policy tool arguments in LADDER's simulator."""
    def run(self,arm):
        root=Path(os.environ["ULTRON_NATIVE_RUNTIME"])
        out=Path(os.environ["ULTRON_NATIVE_RUN"])
        dev=Device(arm,out,root)
        planned=json.loads((root.parent/"archived-actions.json").read_text())
        with (root.parent/"baseline-segments.jsonl").open("w",buffering=1) as log:
            for op in planned:
                start=arm.observation["step"]
                dev.parts=[]
                reply=dev.upstream.execute(op["name"],op["args"])
                print(json.dumps(dict(model_step=op["model_step"],command=op["name"],start=start,end=arm.observation["step"],parts=dev.parts,feedback=reply["execution_feedback"])),file=log)

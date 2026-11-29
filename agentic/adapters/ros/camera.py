"""Fresh RGB capture through the explicitly configured ROS environment."""
import asyncio
import json
from pathlib import Path
import uuid
from agentic.sdk.errors import AgenticError


class Camera:
    def __init__(self, backend):
        self.backend = backend

    async def snapshot(self):
        artifact_id = uuid.uuid4().hex
        directory = self.backend.config.root / "var/data/photos" / artifact_id
        directory.parent.mkdir(parents=True, exist_ok=True)
        if not directory.parent.resolve().is_relative_to(self.backend.config.root):
            raise AgenticError("artifact_path", "Photo directory escapes the deployment root")
        directory.mkdir(mode=0o700)
        config = self.backend.config.ros
        payload = {"directory": str(directory), "artifact_id": artifact_id,
                   "rgb_topic": config.get("rgb_topic", "/depth_cam/rgb0/image_raw"),
                   "timeout": 8, "max_age": 2.0}
        job = asyncio.create_task(asyncio.to_thread(self.backend.run, (Path(__file__).with_name("camera_worker.py")).read_text(), payload, 12))
        try:
            return await asyncio.shield(job)
        except asyncio.CancelledError:
            await asyncio.gather(job, return_exceptions=True)
            raise

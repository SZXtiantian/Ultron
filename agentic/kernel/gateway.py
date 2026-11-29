"""Loopback RPC and authentication; delegates task and operation ownership."""
import asyncio
import hmac
import json
import os
import time
from agentic.sdk.errors import AgenticError
from agentic.protocol.codec import MAX_MESSAGE,encode

class Gateway:
    def __init__(self,kernel):self.kernel=kernel

    def authenticate(self, payload):
        supplied = payload.get("token", "")
        if isinstance(supplied, str) and hmac.compare_digest(supplied, self.kernel.token):
            return True
        if (self.kernel.tasks.current and isinstance(supplied, str) and payload.get("task_id") == self.kernel.tasks.current["id"]
                and hmac.compare_digest(supplied, self.kernel.tasks.current["secret"])):
            return False
        raise AgenticError("unauthorized", "Invalid kernel credential")

    async def dispatch(self, payload):
        admin = self.authenticate(payload)
        method = payload.get("method")
        if method == "health":
            return {"ready": True, "backend": self.kernel.config.robot.get("backend", "mock"), "pid": os.getpid()}
        if method == "catalog":
            return self.kernel.catalog.describe()
        if method == "shutdown":
            if not admin:
                raise AgenticError("unauthorized", "Only the client can stop the kernel")
            self.kernel.stop_requested.set()
            return {"stopping": True}
        if method == "open_task":
            if not admin:
                raise AgenticError("unauthorized", "Only the client can open a task")
            return self.kernel.tasks.open()
        task_id, task_secret = payload.get("task_id"), payload.get("task_secret", "")
        if not self.kernel.tasks.current or task_id != self.kernel.tasks.current["id"] or not isinstance(task_secret, str) or not hmac.compare_digest(task_secret, self.kernel.tasks.current["secret"]):
            raise AgenticError("task_expired", "Task is not active or its credential is invalid")
        if self.kernel.tasks.closing:
            raise AgenticError("task_expired", "Task is closing")
        if time.monotonic() >= self.kernel.tasks.current["deadline"]:
            await self.kernel.tasks.finish()
            raise AgenticError("task_expired", "Task deadline exceeded")
        if method == "close_task":
            operations = await self.kernel.tasks.finish()
            return {"closed": True, "operations": operations}
        if method == "submit":
            return {"id": self.kernel.scheduler.submit(task_id, payload.get("capability"), payload.get("params", {}),
                                                 after=payload.get("after", []), timeout=payload.get("timeout"))}
        if method == "approve":
            if not admin:
                raise AgenticError("unauthorized", "Only the operator client can approve movement")
            self.kernel.scheduler.approve(task_id, payload.get("id"), payload.get("allow"))
            return {"recorded": True}
        if method == "operation":
            return self.kernel.scheduler.get(task_id, payload.get("id"))
        if method == "operations":
            return [op.to_dict() for op in self.kernel.scheduler.operations.values() if op.task_id == task_id]
        raise AgenticError("method", "Unknown RPC method")


    async def handle(self, reader, writer):
        try:
            raw = await asyncio.wait_for(reader.readline(), 10)
            if len(raw) > MAX_MESSAGE or not raw.endswith(b"\n"):
                raise AgenticError("request", "Invalid request size or framing")
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise AgenticError("request", "Request must be an object")
            result = await self.dispatch(payload)
            reply = {"ok": True, "result": result}
        except AgenticError as error:
            reply = {"ok": False, "error": error.to_dict()}
        except (ValueError, TypeError, asyncio.TimeoutError):
            reply = {"ok": False, "error": {"code": "request", "message": "Malformed request"}}
        except Exception:
            reply = {"ok": False, "error": {"code": "internal", "message": "Kernel request failed"}}
        try:
            data = encode(reply)
            if len(data) > MAX_MESSAGE:
                data = encode({"ok": False, "error": {"code": "response_size", "message": "Response too large"}})
            writer.write(data)
            await writer.drain()
        except (ConnectionError, OSError):
            pass
        finally:
            writer.close()
            await writer.wait_closed()


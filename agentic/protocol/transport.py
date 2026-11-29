"""One framed JSON request per connection; only loopback endpoints are accepted."""
import asyncio
import json
from agentic.sdk.errors import AgenticError
from agentic.protocol.codec import MAX_MESSAGE, encode


class Transport:
    def __init__(self, endpoint, task=None):
        if endpoint.get("host") != "127.0.0.1":
            raise AgenticError("endpoint", "Kernel endpoint must be loopback")
        self.endpoint, self.task = endpoint, task

    async def request(self, method, **params):
        data = {"token": self.endpoint["token"], "method": method, **params}
        if self.task:
            data.update(task_id=self.task["id"], task_secret=self.task["secret"])
        raw = encode(data)
        if len(raw) > MAX_MESSAGE:
            raise AgenticError("request_size", "Request too large")
        writer = None
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", self.endpoint["port"], limit=MAX_MESSAGE), 5)
            writer.write(raw)
            await writer.drain()
            response = await asyncio.wait_for(reader.readline(), 10)
            reply = json.loads(response)
            if not reply["ok"]:
                raise AgenticError(reply["error"]["code"], reply["error"]["message"],reply['error'].get('details'))
            return reply["result"]
        except (OSError, ValueError, KeyError, asyncio.TimeoutError):
            raise AgenticError("kernel_unavailable", "Kernel connection or protocol failed") from None
        finally:
            if writer:
                writer.close()
                await writer.wait_closed()

"""Process entry point and deployment-root ownership lock."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import signal
from agentic.config import Config,initialize,private_write
from agentic.sdk.errors import AgenticError
from agentic.kernel.runtime import Kernel


async def serve(root):
    config = Config(root)
    initialize(root)
    lock = config.root / "var/run/kernel.lock"
    # OS-backed lock is released even if the process crashes; stale endpoint can be replaced safely.
    with lock.open("a+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt
                stream.seek(0)
                if stream.read(1) == b"":
                    stream.write(b"0"); stream.flush()
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise AgenticError("already_running", "Kernel already owns this deployment root") from None
        kernel = Kernel(config)
        endpoint_path = config.root / "var/run/kernel.json"
        endpoint = await kernel.start()
        private_write(endpoint_path, json.dumps(endpoint))
        stop = kernel.stop_requested
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop.set)
            except NotImplementedError:
                pass
        print(f"Kernel ready on 127.0.0.1:{endpoint['port']} ({config.robot.get('backend', 'mock')})", flush=True)
        try:
            await stop.wait()
        finally:
            await kernel.stop()
            endpoint_path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, type=Path)
    args = parser.parse_args()
    try:
        asyncio.run(serve(args.root))
    except (AgenticError, OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()

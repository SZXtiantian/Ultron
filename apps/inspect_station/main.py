"""Example App; no App imports, only SDK composition."""


async def run(sdk, station):
    if not isinstance(station, str) or not station.strip() or len(station) > 128:
        from agentic.sdk.errors import AgenticError
        raise AgenticError("arguments", "station must be a non-empty name no longer than 128 characters")
    status = await sdk.robot.status()
    frame = await sdk.robot.snapshot()
    return {"station_label": station, "navigated": False, "status": status, "frame": frame}

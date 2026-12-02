"""Kernel operation state and snapshots."""
from dataclasses import asdict,dataclass,field
from typing import Any
import time

TERMINAL = frozenset({"succeeded", "failed", "timed_out", "cancelled", "blocked"})

@dataclass
class Operation:
    id: str
    task_id: str
    capability: str
    dependencies: list[str]
    state: str = "queued"
    source_node: str | None = None
    app_call: str | None = None
    waiting_reason: str | None = None
    result: Any = None
    error: dict | None = None
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    approval: dict | None = None

    def to_dict(self):
        return asdict(self)

"""Trusted request ownership; never take a Session ID from generated SDK arguments."""
from contextvars import ContextVar
identity = ContextVar('agentic_request_identity', default=None)

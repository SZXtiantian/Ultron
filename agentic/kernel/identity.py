"""Trusted request ownership; never take a Session ID from generated SDK arguments."""
from contextvars import ContextVar
identity = ContextVar('agentic_request_identity', default=None)


def verifying_evidence():
    """True only inside the Kernel's verification and nested inference handlers."""
    return bool((identity.get() or {}).get('verifying_evidence'))

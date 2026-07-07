from __future__ import annotations

from dataclasses import dataclass

from agentic_os.kernel.device_arbitration import DeviceArbiter

from agentic_runtime.errors import ResourceLockedError
from agentic_runtime.types import new_id


@dataclass(frozen=True)
class ResourceLease:
    resource: str
    session_id: str
    skill_call_id: str
    agent_id: str = ""
    lease_id: str = ""
    external_owner: str = ""
    external_lease_id: str = ""
    external_backend: str = ""
    device_lease_id: str = ""

    @property
    def adopted(self) -> bool:
        return bool(self.external_owner)


class ResourceManager:
    def __init__(self) -> None:
        self.kernel = DeviceArbiter()
        self._leases: dict[str, ResourceLease] = {}

    def acquire(
        self,
        resource: str,
        session_id: str,
        skill_call_id: str,
        agent_id: str = "",
        *,
        external_lease: dict | None = None,
    ) -> ResourceLease:
        existing = self._leases.get(resource)
        if existing and existing.session_id != session_id:
            raise ResourceLockedError(f"{resource} locked by {existing.session_id}")
        if existing and existing.skill_call_id != skill_call_id:
            raise ResourceLockedError(f"{resource} already locked by this session")
        if existing:
            return existing
        if external_lease:
            return self._adopt_external_lease(resource, session_id, skill_call_id, agent_id, external_lease)
        owner = f"{session_id}:{skill_call_id}"
        result = self.kernel.acquire(resource, owner, reason="skill_execution")
        if not result.get("success"):
            raise ResourceLockedError(f"{resource} locked by {result.get('owner', 'unknown')}")
        lease = ResourceLease(resource, session_id, skill_call_id, agent_id=agent_id, lease_id=new_id("lease"))
        self._leases[resource] = lease
        return lease

    def release(self, resource: str, session_id: str, skill_call_id: str) -> None:
        existing = self._leases.get(resource)
        if existing and existing.session_id == session_id and existing.skill_call_id == skill_call_id:
            if not existing.adopted:
                self.kernel.release(resource, f"{session_id}:{skill_call_id}")
            self._leases.pop(resource, None)

    def release_by_session(self, session_id: str) -> None:
        for resource, lease in list(self._leases.items()):
            if lease.session_id == session_id:
                if not lease.adopted:
                    self.kernel.release(resource, f"{lease.session_id}:{lease.skill_call_id}")
                self._leases.pop(resource, None)

    def release_by_agent(self, agent_id: str) -> None:
        for resource, lease in list(self._leases.items()):
            if lease.agent_id == agent_id:
                if not lease.adopted:
                    self.kernel.release(resource, f"{lease.session_id}:{lease.skill_call_id}")
                self._leases.pop(resource, None)

    def snapshot(self) -> dict[str, str]:
        return {
            resource: f"{lease.session_id}:{lease.skill_call_id}"
            for resource, lease in sorted(self._leases.items())
        }

    def detailed_snapshot(self) -> dict[str, dict[str, str]]:
        return {
            resource: {
                "resource": lease.resource,
                "session_id": lease.session_id,
                "skill_call_id": lease.skill_call_id,
                "agent_id": lease.agent_id,
                "lease_id": lease.lease_id,
                "external_owner": lease.external_owner,
                "external_lease_id": lease.external_lease_id,
                "external_backend": lease.external_backend,
                "device_lease_id": lease.device_lease_id,
            }
            for resource, lease in sorted(self._leases.items())
        }

    def _adopt_external_lease(
        self,
        resource: str,
        session_id: str,
        skill_call_id: str,
        agent_id: str,
        external_lease: dict,
    ) -> ResourceLease:
        lease_resource = str(external_lease.get("resource_id") or external_lease.get("resource") or "")
        lease_status = str(external_lease.get("status") or "acquired")
        if lease_resource != resource or lease_status != "acquired":
            raise ResourceLockedError(f"{resource} scheduler lease does not match requested resource")

        external_owner = str(external_lease.get("device_owner") or external_lease.get("holder_node_id") or "")
        external_lease_id = str(external_lease.get("lease_id") or "")
        device_lease_id = str(external_lease.get("device_lease_id") or "")
        if not external_owner or not external_lease_id:
            raise ResourceLockedError(f"{resource} scheduler lease is missing owner metadata")

        device_lease = dict(self.kernel.status().get("leases", {}).get(resource) or {})
        if not device_lease:
            raise ResourceLockedError(f"{resource} scheduler lease is not active in device arbiter")
        if str(device_lease.get("owner") or "") != external_owner:
            raise ResourceLockedError(f"{resource} locked by {device_lease.get('owner', 'unknown')}")
        if device_lease_id and str(device_lease.get("lease_id") or "") != device_lease_id:
            raise ResourceLockedError(f"{resource} scheduler device lease id mismatch")

        lease = ResourceLease(
            resource,
            session_id,
            skill_call_id,
            agent_id=agent_id,
            lease_id=external_lease_id,
            external_owner=external_owner,
            external_lease_id=external_lease_id,
            external_backend=str(external_lease.get("backend") or "scheduler.resource_arbiter"),
            device_lease_id=str(device_lease.get("lease_id") or device_lease_id),
        )
        self._leases[resource] = lease
        return lease

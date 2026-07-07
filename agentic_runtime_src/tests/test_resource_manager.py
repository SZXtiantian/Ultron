import pytest

from agentic_runtime.errors import ResourceLockedError
from agentic_runtime.skill_executor.resource_manager import ResourceManager


def test_rejects_duplicate_lock_from_other_session():
    manager = ResourceManager()
    manager.acquire("base", "sess1", "call1")
    with pytest.raises(ResourceLockedError):
        manager.acquire("base", "sess2", "call2")


def test_release_by_session():
    manager = ResourceManager()
    manager.acquire("base", "sess1", "call1")
    manager.release_by_session("sess1")
    assert manager.snapshot() == {}


def test_stop_robot_not_modeled_as_normal_lock():
    manager = ResourceManager()
    manager.acquire("base", "sess1", "call1")
    assert "base" in manager.snapshot()


def test_adopts_matching_scheduler_device_lease_without_releasing_device():
    manager = ResourceManager()
    device = manager.kernel.acquire("arm", "arm_move_camera_pose", reason="scheduler:arm.move_camera_pose")
    lease = manager.acquire(
        "arm",
        "sess1",
        "ksc_1",
        agent_id="agent_1",
        external_lease={
            "lease_id": "lease_scheduler_arm",
            "resource_id": "arm",
            "holder_node_id": "arm_move_camera_pose",
            "holder_agent_id": "agent_1",
            "status": "acquired",
            "device_owner": "arm_move_camera_pose",
            "device_lease_id": device["lease"]["lease_id"],
            "backend": "scheduler.resource_arbiter",
        },
    )

    assert lease.lease_id == "lease_scheduler_arm"
    assert lease.adopted is True
    assert manager.detailed_snapshot()["arm"]["external_owner"] == "arm_move_camera_pose"

    manager.release("arm", "sess1", "ksc_1")

    assert manager.snapshot() == {}
    assert manager.kernel.status()["leases"]["arm"]["owner"] == "arm_move_camera_pose"
    manager.kernel.release("arm", "arm_move_camera_pose")


def test_rejects_scheduler_lease_when_device_owner_does_not_match():
    manager = ResourceManager()
    manager.kernel.acquire("arm", "other_node", reason="scheduler:other")

    with pytest.raises(ResourceLockedError):
        manager.acquire(
            "arm",
            "sess1",
            "ksc_1",
            external_lease={
                "lease_id": "lease_scheduler_arm",
                "resource_id": "arm",
                "holder_node_id": "arm_move_camera_pose",
                "status": "acquired",
                "device_owner": "arm_move_camera_pose",
            },
        )

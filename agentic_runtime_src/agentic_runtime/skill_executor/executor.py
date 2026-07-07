from __future__ import annotations

import time
from typing import Any

from agentic_runtime.audit import AuditLogger
from agentic_os.kernel.access import AccessManager, AccessRequest, AccessResource, AccessSubject
from agentic_runtime.errors import (
    AgenticRuntimeError,
    PermissionDeniedError,
    ResourceLockedError,
    SafetyRejectedError,
    SchemaInvalidError,
    SkillTimeoutError,
)
from agentic_runtime.permission_manager import PermissionManager
from agentic_runtime.skill_registry import SkillRegistry
from agentic_runtime.skill_registry.schema_validator import validate_input
from agentic_runtime.syscall import SkillSyscall, SyscallStatus
from agentic_runtime.types import AppManifest, SkillCall, SkillManifest, SkillResult

from .cancellation import CancellationManager
from .dispatcher import SkillDispatcher
from .resource_manager import ResourceManager
from .timeout import run_with_timeout


class SkillExecutor:
    def __init__(
        self,
        registry: SkillRegistry,
        permission_manager: PermissionManager,
        resource_manager: ResourceManager,
        dispatcher: SkillDispatcher,
        audit_logger: AuditLogger,
        cancellation_manager: CancellationManager | None = None,
        syscall_store=None,
        session_manager=None,
        access_manager: AccessManager | None = None,
        event_sink=None,
        agent_lifecycle=None,
    ) -> None:
        self.registry = registry
        self.permission_manager = permission_manager
        self.resource_manager = resource_manager
        self.dispatcher = dispatcher
        self.audit_logger = audit_logger
        self.cancellation_manager = cancellation_manager or CancellationManager()
        self.syscall_store = syscall_store
        self.session_manager = session_manager
        self.access_manager = access_manager
        self.event_sink = event_sink
        self.agent_lifecycle = agent_lifecycle

    async def execute(
        self,
        app: AppManifest,
        skill_name: str,
        args: dict[str, Any] | None = None,
        session_id: str = "default",
        *,
        call_id: str = "",
        agent_id: str = "",
        kernel_internal: bool = False,
        kernel_metadata: dict[str, Any] | None = None,
    ) -> SkillResult:
        args = dict(args or {})
        kernel_metadata = dict(kernel_metadata or {})
        if self.agent_lifecycle is not None:
            if not agent_id and not kernel_internal:
                return SkillResult(
                    success=False,
                    error_code="AGENT_ID_REQUIRED",
                    reason="agent_id is required for ordinary skill execution",
                    recoverable=False,
                    suggested_recovery=["start_agent_session"],
                )
            if agent_id:
                decision = self.agent_lifecycle.admit_syscall(agent_id=agent_id, operation_type=skill_name)
                if not decision.success:
                    return SkillResult(
                        success=False,
                        error_code=decision.error_code,
                        reason=str(decision.response_message or decision.metadata.get("reason", "")),
                        recoverable=False,
                        suggested_recovery=["resume_agent", "start_new_session"],
                    )
        started = time.monotonic()
        permission_result = "not_checked"
        safety_result = "not_required"
        resource_result = "not_required"
        try:
            skill = self.registry.get_skill(skill_name, app_id=app.name)
        except KeyError as exc:
            call = SkillCall(skill_name, args, app.name, session_id, call_id=call_id) if call_id else SkillCall(skill_name, args, app.name, session_id)
            result = SkillResult(
                success=False,
                error_code="SKILL_NOT_FOUND",
                reason=str(exc),
                recoverable=False,
                suggested_recovery=["check_skill_registry"],
            )
            result.audit_id = self._audit(
                call,
                permission_result,
                safety_result,
                resource_result,
                "unconfigured",
                "rejected",
                result.error_code,
                started,
                result.to_dict(),
            )
            return result
        call = SkillCall(skill.name, args, app.name, session_id, call_id=call_id) if call_id else SkillCall(skill.name, args, app.name, session_id)
        if bool(skill.implementation.get("correlation_id_from_call", False)) and call.call_id and not args.get("correlation_id"):
            args["correlation_id"] = call.call_id
        syscall = SkillSyscall.create(app.name, session_id, skill.name, args)
        self._record_syscall(syscall)
        self._set_current_skill(session_id, skill.name)
        acquired: list[tuple[str, str]] = []
        adopted_scheduler_lease = False
        backend_name = str(skill.implementation.get("audit_backend") or skill.implementation.get("type", "unconfigured"))

        try:
            validate_input(skill.input_schema, args)
            self.permission_manager.check(app, skill)
            permission_result = "allowed"
            syscall.permission_result = permission_result

            if self._requires_access_check(skill):
                if self.access_manager is None:
                    raise PermissionDeniedError(
                        "kernel access manager is required for robot and human-facing capability execution",
                        code="ACCESS_MANAGER_UNAVAILABLE",
                    )
                access_decision = self.access_manager.check(
                    AccessRequest(
                        subject=AccessSubject(app_id=app.name, agent_name=app.name, permissions=tuple(app.permissions)),
                        action="execute",
                        resource=AccessResource(self._access_resource_type(skill), skill.name),
                        irreversible=self._requires_intervention(skill),
                        reason=f"runtime skill execution: {skill.name}",
                    )
                )
                if not access_decision.allowed:
                    raise PermissionDeniedError(
                        access_decision.reason or access_decision.error_code,
                        code=access_decision.error_code or "PERMISSION_DENIED",
                    )

            if bool(skill.implementation.get("cancels_session", False)):
                self.cancellation_manager.cancel_session(session_id)

            if self._requires_safety(skill.safety_constraints):
                safety_response = await self.dispatcher.check_safety(skill, args, app.name)
                self._emit_event(
                    "robot.safety_checked",
                    app_id=app.name,
                    session_id=session_id,
                    skill_name=skill.name,
                    allowed=bool(safety_response.get("allowed", False)),
                    error_code=str(safety_response.get("error_code", "")),
                )
                if not safety_response.get("allowed", False):
                    raise SafetyRejectedError(
                        safety_response.get("error_code", "SAFETY_REJECTED"),
                        safety_response.get("reason", "safety rejected"),
                    )
                safety_result = "allowed"
                syscall.safety_result = safety_result

            for resource in skill.resource_requirements.get("locks", []):
                scheduler_lease = _scheduler_lease_for_resource(kernel_metadata, str(resource))
                lease = self.resource_manager.acquire(
                    str(resource),
                    session_id,
                    call.call_id,
                    agent_id=agent_id,
                    external_lease=scheduler_lease,
                )
                adopted_scheduler_lease = adopted_scheduler_lease or lease.adopted
                handle_id = ""
                if self.agent_lifecycle is not None and agent_id:
                    handle_id = self.agent_lifecycle.register_resource(
                        agent_id=agent_id,
                        resource_type="scheduler_skill_lock" if lease.adopted else "skill_lock",
                        resource_id=str(resource),
                        backend=lease.external_backend or "skill_executor.resource_manager",
                        session_id=session_id,
                        skill_call_id=call.call_id,
                        lease_id=lease.lease_id,
                        metadata={
                            "scheduler_resource_lease_reused": lease.adopted,
                            "external_owner": lease.external_owner,
                            "device_lease_id": lease.device_lease_id,
                        },
                    )
                acquired.append((str(resource), handle_id))
            if acquired:
                resource_result = "scheduler_lease_reused" if adopted_scheduler_lease else "locked"
                syscall.resource_lock_result = resource_result
                if adopted_scheduler_lease:
                    self._emit_event(
                        "runtime.resource.scheduler_lease_reused",
                        app_id=app.name,
                        session_id=session_id,
                        skill_name=skill.name,
                        agent_id=agent_id,
                        call_id=call.call_id,
                    )

            operation_timeout_s = int(args.get("timeout_s") or skill.timeout_s)
            timeout_s = operation_timeout_s + int(skill.safety_constraints.get("runtime_timeout_margin_s", 0))
            try:
                cancel_event = self.cancellation_manager.event_for(session_id, call.call_id)
            except TypeError:
                cancel_event = self.cancellation_manager.event_for(session_id)
            syscall.mark_started(SyscallStatus.EXECUTING)
            self._record_syscall(syscall)
            raw = await run_with_timeout(
                self.dispatcher.dispatch(
                    skill=skill,
                    args=args,
                    app_id=app.name,
                    session_id=session_id,
                    cancel_event=cancel_event,
                    call_id=call.call_id,
                ),
                timeout_s,
            )
            result = self._result_from_backend(raw)
            status = "succeeded" if result.success else self._status_for_error(result.error_code)
            audit_id = self._audit(
                call,
                permission_result,
                safety_result,
                resource_result,
                backend_name,
                status,
                result.error_code,
                started,
                result.to_dict(),
            )
            result.audit_id = audit_id
            syscall.permission_result = permission_result
            syscall.safety_result = safety_result
            syscall.resource_lock_result = resource_result
            syscall.finish(
                self._syscall_status(status),
                result=result.to_dict(),
                error_code=result.error_code,
                audit_id=audit_id,
            )
            self._record_syscall(syscall)
            return result

        except (PermissionDeniedError, SafetyRejectedError, ResourceLockedError, SchemaInvalidError, SkillTimeoutError) as exc:
            if isinstance(exc, PermissionDeniedError):
                permission_result = "denied"
            elif isinstance(exc, SafetyRejectedError):
                safety_result = "denied"
            elif isinstance(exc, ResourceLockedError):
                resource_result = "denied"
            status = "timeout" if isinstance(exc, SkillTimeoutError) else "rejected"
            result = SkillResult(
                success=False,
                error_code=exc.code,
                reason=exc.message,
                recoverable=exc.recoverable,
                suggested_recovery=list(exc.suggested_recovery),
            )
            result.audit_id = self._audit(
                call,
                permission_result,
                safety_result,
                resource_result,
                backend_name,
                status,
                result.error_code,
                started,
                result.to_dict(),
            )
            syscall.permission_result = permission_result
            syscall.safety_result = safety_result
            syscall.resource_lock_result = resource_result
            syscall.finish(
                self._syscall_status(status),
                result=result.to_dict(),
                error_code=result.error_code,
                audit_id=result.audit_id,
            )
            self._record_syscall(syscall)
            return result
        except Exception as exc:
            result = SkillResult(
                success=False,
                error_code="UNEXPECTED_ERROR",
                reason=str(exc),
                recoverable=True,
                suggested_recovery=["retry", "ask_human", "cancel"],
            )
            result.audit_id = self._audit(
                call,
                permission_result,
                safety_result,
                resource_result,
                backend_name,
                "failed",
                result.error_code,
                started,
                result.to_dict(),
            )
            syscall.permission_result = permission_result
            syscall.safety_result = safety_result
            syscall.resource_lock_result = resource_result
            syscall.finish(
                SyscallStatus.FAILED,
                result=result.to_dict(),
                error_code=result.error_code,
                audit_id=result.audit_id,
            )
            self._record_syscall(syscall)
            return result
        finally:
            for resource, handle_id in acquired:
                try:
                    self.resource_manager.release(resource, session_id, call.call_id)
                except Exception as exc:
                    if self.agent_lifecycle is not None and handle_id:
                        self.agent_lifecycle.mark_resource_release_failed(
                            handle_id,
                            error_code="AGENT_RESOURCE_RELEASE_FAILED",
                            message=str(exc),
                        )
                    continue
                if self.agent_lifecycle is not None and handle_id:
                    self.agent_lifecycle.mark_resource_released(handle_id)
            if hasattr(self.cancellation_manager, "clear_call"):
                self.cancellation_manager.clear_call(session_id, call.call_id)

    async def checkpoint_capability(self, syscall, **metadata: Any) -> SkillResult:
        query = getattr(syscall, "query", None)
        params = dict(getattr(query, "params", {}) or getattr(syscall, "params", {}) or {})
        skill_name = str(getattr(query, "skill_name", "") or params.get("skill_name") or getattr(syscall, "operation_type", ""))
        app_id = str(getattr(query, "app_id", "") or getattr(syscall, "agent_name", "") or metadata.get("app_id") or "kernel")
        session_id = str(
            getattr(query, "session_id", "")
            or getattr(query, "metadata", {}).get("session_id", "")
            or params.get("session_id", "")
            or metadata.get("session_id", "")
            or "kernel"
        )
        permissions = tuple(getattr(query, "metadata", {}).get("permissions") or params.get("permissions") or ())
        app = AppManifest(
            name=app_id,
            version="kernel",
            description="kernel robot checkpoint request",
            entrypoint="kernel:robot_checkpoint",
            permissions=list(permissions),
            required_capabilities=[],
        )
        started = time.monotonic()
        permission_result = "not_checked"
        safety_result = "not_required"
        resource_result = "not_required"
        backend_name = "checkpoint_capability"
        call = SkillCall(skill_name or "unknown", params, app.name, session_id, call_id=str(getattr(syscall, "syscall_id", "") or "checkpoint"))

        try:
            skill = self.registry.get_skill(skill_name)
            self.permission_manager.check(app, skill)
            permission_result = "allowed"
            if self._requires_access_check(skill):
                if self.access_manager is None:
                    raise PermissionDeniedError(
                        "kernel access manager is required for robot checkpoint capability",
                        code="ACCESS_MANAGER_UNAVAILABLE",
                    )
                access_decision = self.access_manager.check(
                    AccessRequest(
                        subject=AccessSubject(app_id=app.name, agent_name=app.name, permissions=tuple(app.permissions)),
                        action="execute",
                        resource=AccessResource(self._access_resource_type(skill), skill.name),
                        irreversible=self._requires_intervention(skill),
                        reason=f"runtime checkpoint request: {skill.name}",
                    )
                )
                if not access_decision.allowed:
                    raise PermissionDeniedError(
                        access_decision.reason or access_decision.error_code,
                        code=access_decision.error_code or "PERMISSION_DENIED",
                    )
            raw = await self.dispatcher.checkpoint_capability(
                skill,
                params,
                app.name,
                session_id,
                syscall_id=str(getattr(syscall, "syscall_id", "")),
                metadata=dict(metadata),
            )
            result = self._result_from_backend(raw)
            status = "succeeded" if result.success else self._status_for_error(result.error_code)
        except KeyError as exc:
            result = SkillResult(
                success=False,
                error_code="SKILL_NOT_FOUND",
                reason=str(exc),
                recoverable=False,
                suggested_recovery=["check_skill_registry"],
            )
            status = "rejected"
        except PermissionDeniedError as exc:
            permission_result = "denied"
            result = SkillResult(
                success=False,
                error_code=exc.code,
                reason=exc.message,
                recoverable=False,
                suggested_recovery=list(exc.suggested_recovery),
            )
            status = "rejected"
        except Exception as exc:
            result = SkillResult(
                success=False,
                error_code="SCHEDULER_PREEMPTION_UNSUPPORTED",
                reason=str(exc),
                recoverable=True,
                suggested_recovery=["retry", "cancel"],
            )
            status = "failed"

        result.audit_id = self._audit(
            call,
            permission_result,
            safety_result,
            resource_result,
            backend_name,
            status,
            result.error_code,
            started,
            result.to_dict(),
        )
        self._emit_event(
            "skill.checkpoint",
            app_id=app.name,
            session_id=session_id,
            skill_name=skill_name,
            syscall_id=str(getattr(syscall, "syscall_id", "")),
            success=result.success,
            error_code=result.error_code,
            audit_id=result.audit_id,
        )
        return result

    def _requires_safety(self, constraints: dict[str, Any]) -> bool:
        return bool(
            constraints.get("require_known_place")
            or constraints.get("require_localized")
            or constraints.get("require_estop_released")
            or constraints.get("forbidden_zone_check")
            or constraints.get("camera_target_allowlist")
            or constraints.get("named_action_allowlist")
            or constraints.get("workspace_bounds_check")
            or constraints.get("gripper_allowlist")
        )

    def _requires_access_check(self, skill: SkillManifest) -> bool:
        return bool(skill.access.get("required", False))

    def _access_resource_type(self, skill: SkillManifest) -> str:
        return str(skill.access.get("resource_type") or "skill")

    def _requires_intervention(self, skill: SkillManifest) -> bool:
        return bool(skill.access.get("irreversible", False))

    def _result_from_backend(self, raw: dict[str, Any]) -> SkillResult:
        if not isinstance(raw, dict):
            return SkillResult(
                success=False,
                data={"raw_type": type(raw).__name__},
                error_code="SKILL_RESULT_INVALID",
                reason="skill backend response must be an object",
                recoverable=True,
                suggested_recovery=["check_backend_contract"],
            )
        if "success" in raw:
            if not isinstance(raw["success"], bool):
                return self._invalid_backend_result(raw, "skill backend response success field must be boolean")
            success = raw["success"]
        elif "answered" in raw:
            if not isinstance(raw["answered"], bool):
                return self._invalid_backend_result(raw, "skill backend response answered field must be boolean")
            success = raw["answered"]
        else:
            return SkillResult(
                success=False,
                data=dict(raw),
                error_code="SKILL_RESULT_INVALID",
                reason="skill backend response missing success field",
                recoverable=True,
                suggested_recovery=["check_backend_contract"],
            )
        if success:
            data = dict(raw)
            data.pop("success", None)
            return SkillResult(success=True, data=data)
        error_code = str(raw.get("error_code") or "SKILL_BACKEND_FAILED")
        return SkillResult(
            success=False,
            data=dict(raw),
            error_code=error_code,
            reason=str(raw.get("reason", raw.get("message", "skill failed"))),
            recoverable=True,
            suggested_recovery=["retry", "ask_human", "cancel"],
        )

    def _invalid_backend_result(self, raw: dict[str, Any], reason: str) -> SkillResult:
        return SkillResult(
            success=False,
            data=dict(raw),
            error_code="SKILL_RESULT_INVALID",
            reason=reason,
            recoverable=True,
            suggested_recovery=["check_backend_contract"],
        )

    def _status_for_error(self, error_code: str) -> str:
        if error_code in {"SKILL_CANCELLED", "HUMAN_CANCELLED"}:
            return "cancelled"
        if error_code in {"SKILL_TIMEOUT", "NAVIGATION_TIMEOUT"}:
            return "timeout"
        return "failed"

    def _syscall_status(self, skill_status: str) -> str:
        if skill_status == "succeeded":
            return SyscallStatus.DONE
        if skill_status == "timeout":
            return SyscallStatus.TIMEOUT
        if skill_status == "cancelled":
            return SyscallStatus.CANCELLED
        if skill_status == "rejected":
            return SyscallStatus.REJECTED
        return SyscallStatus.FAILED

    def _record_syscall(self, syscall: SkillSyscall) -> None:
        if self.syscall_store is not None:
            self.syscall_store.append(syscall.session_id, syscall.to_dict())

    def _set_current_skill(self, session_id: str, skill_name: str) -> None:
        if self.session_manager is not None:
            self.session_manager.set_current_skill(session_id, skill_name)

    def _audit(
        self,
        call: SkillCall,
        permission_result: str,
        safety_result: str,
        resource_result: str,
        backend: str,
        status: str,
        error_code: str,
        started: float,
        result: dict[str, Any] | None = None,
    ) -> str:
        return self.audit_logger.write(
            {
                "app_id": call.app_id,
                "session_id": call.session_id,
                "skill_name": call.skill_name,
                "args": call.args,
                "permission_result": permission_result,
                "safety_result": safety_result,
                "resource_lock_result": resource_result,
                "backend": backend,
                "status": status,
                "error_code": error_code,
                "duration_ms": int((time.monotonic() - started) * 1000),
                "result": result or {},
            }
        )

    def _emit_event(self, event_type: str, **metadata: Any) -> None:
        if self.event_sink is not None:
            self.event_sink.emit(event_type, **metadata)


def raise_for_result(result: SkillResult) -> None:
    if result.success:
        return
    code = result.error_code
    message = result.reason
    if code == "PERMISSION_DENIED":
        raise PermissionDeniedError(message)
    if code in {"FORBIDDEN_ZONE", "ESTOP_PRESSED", "ROBOT_NOT_LOCALIZED", "SAFETY_REJECTED"}:
        raise SafetyRejectedError(code, message)
    if code in {"SKILL_TIMEOUT", "NAVIGATION_TIMEOUT"}:
        raise SkillTimeoutError(message)
    if code == "RESOURCE_LOCKED":
        raise ResourceLockedError(message)
    if code == "SCHEMA_INVALID":
        raise SchemaInvalidError(message)
    raise AgenticRuntimeError(code or "UNEXPECTED_ERROR", message or "skill failed")


def _scheduler_lease_for_resource(kernel_metadata: dict[str, Any], resource: str) -> dict[str, Any] | None:
    if str(kernel_metadata.get("scheduler_component") or "") != "environment_aware_dag":
        return None
    leases = kernel_metadata.get("scheduler_resource_leases") or []
    if not isinstance(leases, list):
        return None
    for item in leases:
        if isinstance(item, dict) and str(item.get("resource_id") or item.get("resource") or "") == resource:
            return dict(item)
    return None

# Scheduling, queues, ACBs and resources

Each accepted script owns one ACB; every SDK submission owns an Operation. AST/IR/DAG validation preserves ordinary await order. Explicit submit/after/wait expresses parallelism. Client replies, planning, compaction and summaries share the Model lane with SDK LLM calls, but own Session/model request IDs rather than synthetic ACBs.

| Lane | Purpose | Default inflight limit | Available now |
| --- | --- | --- | --- |
| Model | LLM/VLM/VLA inference | 2 | LLM only |
| Memory | Explicit factual memory | 4 | Scoped lexical search/write/delete |
| Disembodied | External tools | 4 | Reserved, disabled |
| Storage | Public file/object operations | 4 | Reserved, disabled |
| Perception | Images, clouds, transforms | 2 | Robot perception methods |
| Manipulation | Arm/gripper/joints/base direct control, feedback and kinematics | 4 (command: 1) | Other Robot methods |
| Navigation | Navigation goals/backend execution | 1 | Reserved, disabled |

Trusted services assign lanes. Classification does not grant motion permission. Host metadata/timers and management operations do not consume business lane slots. Cancellation, approval, status and internal persistence never wait behind the work they manage.

Admission selects ready candidates and atomically reserves the lane slot and all required resources. Resources owns capacity accounting, inherited phase leases and quarantine. Different lanes can conflict on a base/GPU; the same lane can run independent backends. Resource capacity defaults to one, so a Model limit of two still runs one llm request unless its resource capacity is increased. Robot interfaces now use parameter-resolved claims: shared stationary state, exclusive actuator control, and serialized ROS backend channels. Device capacity stays one.

FIFO chooses the oldest feasible request while respecting earlier conflicting resource requests. Unrelated blocked requests do not hold up the entire lane. When mixed with Fair lanes, Fair candidates may still rotate ahead. Fair rotates toward another Session and prioritizes candidates aged five seconds; it is not strict weighted round robin. A phase child may bypass external requests blocked by that phase lease, avoiding deadlock. Quarantine is checked even with inherited leases. No physical time slicing is implemented.

```toml
[kernel]
scheduling = "fifo"
queue_timeout = 300
max_workers = 4
max_tasks = 64

[kernel.queues.model]
policy = "fair"
max_inflight = 2
max_pending = 128
per_session_pending = 32

[kernel.resources]
llm = 2
```

All seven lanes accept these overrides, plus per_session_inflight and kind_limits. Unknown or invalid options fail configuration validation. Pending limits count ready waiting requests; per-Session limits include its ACBs and model requests. Full queues return queue_full without retry. Approval/dependencies do not occupy lane slots. queue_timeout bounds ready queue waits and model admission (also ACB predecessor/worker admission); per-call execution deadlines start at dispatch. Script task_timeout remains independent.

Cancellation revokes submissions, terminates owned worker/model process groups and waits for cleanup. Unknown physical completion quarantines resources before lease release. Local cancellation cannot guarantee provider billing stops. No generic hardware emergency stop or automatic recovery exists. Restart marks unfinished tasks interrupted and never resumes them.

Use agentic resource list --json to inspect seven lane enabled/policy/limits/running/pending fields, resource leases and quarantine. Operations record queue, ready_at, queue_wait_s and wait reason. ACB operation graphs include queue metadata. var/log/models.jsonl records Session, purpose, prompt hash and timing, without raw prompts or secrets. Operator verification is required for agentic resource reset NAME --verified-stopped.


## Unified SDK, queue and resource descriptors

SDK namespaces describe developer-facing capabilities. Explicit kernel/bindings.py profiles assign queue and request kind; trusted adapter services declare ResourceClaim(name,mode,units). Public SDK names remain unchanged. Kind is query/compute/plan/command/artifact/write/model/timer/internal and never grants motion permission. Catalog exports kind and resource_claims in addition to resource names.

Resource access is exclusive, shared (readers only, at most 64 leases), or capacity (weighted units, bounded by configured capacity). Incompatible modes cannot bypass each other. Robot readers share stationary-state claims and remain incompatible with commands changing that state. Explicit-input FK only uses the vendor kinematics channel; servo feedback is independently serialized. Argument-resolved claims cannot exceed the published envelope. Memory searches use shared access, writes exclusive, and model/worker slots capacity access.

Queue-local FIFO/Fair selects candidates; cross-queue arbitration rotates equally with aging. Aged conflicting writers/large-capacity requests block new conflicting entrants, so existing users can drain. Phase children retain the lease-deadlock exception. Manipulation defaults to four total inflight requests, one command, while explicit lower max_inflight overrides still apply. Per-Session and per-kind inflight quotas are checked atomically with resource claims. Update kind_limits.query without removing the default command limit.

All admission requests carry id, owner(session_id, optional acb_id, source), queue, kind and claims. Client models do not invent ACBs. Resource snapshots include access modes, blocked resources, Session/kind occupancy and per-process lease statistics; completed counts reclaimed leases, not successful physical goals. running_s and cancellation_s can overlap and must not be added.

Long-running Jobs and sensor subscriptions remain future interfaces. They will separate submission slots from long-lived device ownership; VLA acquisition/inference/control must use the same resource arbitration. No Job, streaming, real navigation or VLA SDK is advertised yet. See the [full unified design](../../zh/agentic-runtime/capability-design.md).


Robot operations record actual resource_claims and uncertain_resources. Quarantine follows the actuators that could have changed; an unrelated calculation service is not quarantined as physical motion. Pending backend cleanup still isolates every actual claim. Resource admission owns its deadline and lease context; cancellation-preserving deadlines avoid Python 3.10 wait_for notification races. Caller cancellation drains child cleanup before resources are released. See the [per-interface resource policy](../../zh/kernel-modules/robot-resources.md).

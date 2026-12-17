# Offline ACB runtime

Opt in only via trusted ControlStore edits on a fresh parent before acquisition.
Set runtime_kind=offline, test_limit=2 and test_message. A message is removed
before dispatch. Idle returns WAITING_HUMAN. A missing Session on resume
fails closed. No automatic replay or device access. Native remains default.

ULTRON_HARNESS_BUILD contains dsh at 9e7a0955611d0ce6ad198b8b750cbb90ee1d120b
(0.3.0-rc.4), tools/node_modules/node/bin/node 26.13.1, pnpm 11.28.5.
Use frozen lockfile, native system and host lib builds. Desktop packaging
requires Git metadata and is outside the SDK path. Python SDK and binary
wheel metadata are 0.0.0.dev0. Use source SDK with /opt/conda/bin/python,
not an unverified wheel. PINS checks CLI entry and SDK API only. The host
installation, built dependencies and system libraries must be trusted.

The subprocess owns synchronous stdio initialize, session prompt and
resume_session. start_session allocates a handle. Only completed turns
are checkpointed. Pause tears down the worker process group. Landlock ABI
6 scopes signals and filesystem, seccomp denies network. Each parent has
a private home and cwd. The offline plugin installs a local replay adapter
via llm.registerAdapter, checks the model-visible tool list and logs the
actual sessionId. No HTTP keys, global environment or paid requests.
This fixture has two responses per process. Test quotas are not billing.
No changes to native history, physical recovery or execution.

## Offline delegation

offline-team inputs are bounded lists of [role,scope,test-task]. Host
reserves experiment slots on the Parent. Agent bindings live in team,
never in children. The deterministic provider uses the actual registered
parent Agent with startActivation (spawn, caller delivery), then sendMessage
and subagent/end for warm or cold continuation. session-query is required
for restoration. Defaults 8 active and depth 1 are overridden to 2 and 1.
Settled notices are consumed without redelegating the original prompt.
No fork, external provider or physical tools. Pending work fails closed
on restart. Advice is journaled separately from Operation receipts.

## Metered provider

Gateway(runtime,kernel,facts) before start enables the host transport.
An isolated CLI has only the registered local adapter. No network, provider
key or general invoke tool. Native Models.start owns the scheduled request,
attempt, output cap, cancellation, reservation and actual usage. A missing
usage receipt leaves the reservation unresolved. The role and live
activation are taken from the owning row. Test-only offline-team can route
child inference to the same host. Its deterministic root dispatch is not
a billable model invocation. Normal root uses the gateway profile directly.
An adapter exchange is serialized through private FIFOs. Use the compact
command explicitly. Never trust a summary over the next host projection.

Only host views task.read, operation.read and episode-scoped world.read
are allowed. No raw artifact paths are requested by this provider.
grasp.plan, placement.plan and evidence.verify can bind evidence or change
state. They stay on the controlled execution path. No SDK device methods.
The text bridge does not advertise arbitrary tools, image upload or
streaming. Existing native VLM image handling stays under Models.start.

For test_harness_gateway the loopback provider reports a synthetic 25+5
per attempt. Cache hits and cost per completed physical goal unavailable.
No actual goals completed. The 50-turn input reports exclude the separate
compaction request from the bytes series and include it in the bill.

## Static transfer proposal

Run python -m unittest discover -s tests -p test_harness_policy.py -v with
ULTRON_HARNESS_BUILD set to the isolated installation. This explicit
offline entry reads v40 live-step0 and the task instruction, writes
preview.json outside the repo, and intercepts both submission methods.
The deterministic test model returns the example order. This proves
schema, transport and compilation only. No claim about physical feasibility.
The root proposes the remaining ordering and one typed transfer macro.
Only IDs from the host state become literal AST nodes. Each action
reads a plan or receipt. Missing evidence never marks a goal complete.
The native catalog and permission checker run without an active graph.

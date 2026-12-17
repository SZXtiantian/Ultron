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

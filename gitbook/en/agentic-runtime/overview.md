# Task execution pipeline

## From request to result

1. The client reads the current request, history, capability catalog, App metadata and Skills.
2. The model returns JSON with either `kind="policy"` and complete `source`, or `kind="clarification"` and a message. Clarification runs no task.
3. The execution layer saves the draft and checks its AST against the policy subset.
4. Execution obtains the Kernel's single active task identity and launches a separate Python worker.
5. The worker receives `sdk` and `apps`. SDK submissions pass validation, motion admission, confirmation, dependencies and resource scheduling before reaching a domain service and adapter.
6. The Kernel validates output contracts and records operations. Task closure cancels remaining work and saves the result.
7. The client supplies the report to the model for a natural-language reply. Summary failure never retries hardware.

JSON object mode does not guarantee a valid response. Outer response validation and AST policy validation remain necessary. The policy validator lives in `agentic/execution/policy.py`.

## Three meanings of planning

| Entry | Behavior | Motion |
| --- | --- | --- |
| CLI `--plan-only` | Generate, validate and save a policy without running its SDK/App calls | None; no hardware validation |
| `pick_block(mode="plan")` | Run sensing, localization and two arm-target prechecks | No actuator motion; real sensors are read on ROS |
| `plan_arm_move` / `plan_relative_move` | Build a short-lived single-use plan from feedback and kinematics | No actuator command |

## Policy subset

The entry point is `async def main(sdk, apps)` with an explicit return. Supported constructs include local assignments, lists/dicts, unpacking, indexing, local container item assignment, if, comparisons, Boolean expressions, addition/subtraction and `len`. Access declared SDK result attributes and index App dictionaries.

Imports, loops, extra functions, try, private attributes, attribute assignment, arbitrary files/processes/network and dynamic execution are forbidden. `sdk`, `apps`, `len` and `main` are reserved. Await every SDK/App call except a domain Call passed directly to `sdk.submit`.

## Records and identities

A draft ID may differ from the executed task ID. Drafts, tasks, App plans and SDK arm plans have different identities. See [execution records](../reference/records.md).

## Variable checks

Before any SDK effect, validation checks definite assignment across reachable branches. Python literals are True, False and None; lowercase JSON literals are rejected as undefined names with source locations. Runtime policy errors also report exception type and policy line, while completed SDK operations remain recorded.

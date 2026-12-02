# Execution records and artifacts

## Locations

| Path relative to deployment | Content |
| --- | --- |
| `var/conversations/<id>/context.json` | Current summary and user/assistant messages |
| `var/tasks/<draft_id>/model.txt` | Raw planning text from the conversational client |
| `var/tasks/<draft_id>/model.json` | Model, finish reason, usage, character counts and JSON-mode metadata |
| `var/tasks/<draft_id>/policy.py` | Candidate policy |
| `var/tasks/<draft_id>/validation.json` | prepared/rejected status and non-execution marker |
| `var/tasks/<task_id>/policy.py` | Executed or plan-only policy |
| `var/tasks/<task_id>/request.txt` | Request text when supplied by the entry point |
| `var/tasks/<task_id>/operations.json` | Operation states, results, errors and approvals |
| `var/tasks/<task_id>/result.json` | Task report |
| `var/data/photos/<artifact_id>/` | Real image and acquisition metadata |
| `var/data/apps/<app_id>/` | App-private state |
| `var/log/` | Kernel logs and operation events |
| `var/run/kernel.json` | Authenticated local endpoint, not user configuration |
| `var/install.json` | Installation version and managed-extension metadata |

Files vary by entry point and failure stage; not every directory contains all files. Drafts, tasks, artifacts and App plans can have different IDs.

## What the summary model receives

The client sends the current request and a compact report containing `ok`, `mode`, `executed`, `task_id`, `error`, `result` and operation capability/state/error/result/approval decision. It does not upload every log, source file or image pixel.

The model explains completion, failure, skipped work, simulation and uncertainty relevant to the current goal. Grasp-specific verification does not belong in an ordinary move/photo summary. A model summary is not a fresh device measurement.

`/clear` removes conversation context, not task records or artifacts. Records may contain requests and device data; review them before sharing. Credentials should never be written into these records.

## ACBs and events

var/tasks/<acb_id>/acb.json stores state, process ID, the static graph and runtime operation graph; configurations.json snapshots App settings at submission. var/log/tasks.jsonl is the sequenced event journal. var/data/resource_faults.json persists quarantine across restarts. Each conversation has meta.json, mode.txt and context.json.

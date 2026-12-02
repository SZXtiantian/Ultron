# App manifest and configuration

## Manifest

`apps/<app_id>/app.toml` combines identity, task arguments, persistent defaults and validation:

```toml
id = "example_app"
description = "Describe the executable behavior and limits."
parameters = ["target"]
optional_parameters = ["mode"]

[config]
arm_duration_s = 3.0

[config_schema.arm_duration_s]
type = "number"
minimum = 1.0
maximum = 10.0
```

| Field | Required | Meaning |
| --- | --- | --- |
| `id` | Yes | Matches the flat App directory name |
| `description` | Yes | Executable behavior and limits |
| `parameters` | Yes | Required task parameter names; may be empty |
| `optional_parameters` | No | Optional task parameter names |
| `config` | No | Persistent default values |
| `config_schema` | With config | Matching keys declaring each setting's type and bounds |

Supported settings are scalar `number`, `integer`, `string` and `boolean`, with applicable `minimum/maximum`, `minLength/maxLength`, `enum` and `description`. Nested configuration and array settings are unsupported. Booleans are not numbers, and NaN/Infinity are rejected.

## User overrides

Optional `config/apps/<app_id>.toml` contains only changed fields:

```toml
arm_duration_s = 4.0
```

Loading applies App defaults, then top-level user overrides, then validates the result. Invalid defaults raise `app_manifest`. Unknown user fields, invalid types, bounds or TOML raise `app_configuration` before App import or SDK calls. Apps retain business and cross-field checks.

No user file is needed when defaults are sufficient. The old `defaults.toml` has been removed. Task arguments and per-field environment variables do not participate in this merge.

## Inspection and model visibility

```bash
agentic app-config pick_block
agentic app-config pick_block --json
```

The result includes effective `values`, per-field `sources` (app/user), default/override paths and override-file presence. The query starts no Kernel and imports no App.

The model's App catalog contains only identity, description and task argument lists. Persistent configuration and its Schema stay outside that catalog so settings are not confused with task arguments.

## Phase resource leases

Trusted Apps can declare [resource_scopes] with lists of robot.* or mock.* resources, and use async with context.scope(sdk, "execution") around a consistency-sensitive phase. Kernel policies admit and reclaim leases. Nested scopes are rejected; Apps cannot release while SDK operations remain active. pick_block reserves arm/gripper/camera/base for its actuation phase.

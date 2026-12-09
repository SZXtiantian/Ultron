# Using Apps

An App is executable Python written by an application developer. A Skill describes usage and parameters; execution runs `main.py`, not the Skill text.

```python
async def main(sdk, apps):
    return await apps.run("inspect_station", station="station-a")
```

To skip model planning:

```bash
agentic app run inspect_station --args '{"station":"station-a"}'
```

## Built-in Apps

| App | Purpose | Exclusions |
| --- | --- | --- |
| `inspect_station` | Query status and capture at the current location with a station label | No navigation, anomaly detection or arrival verification |
| `pick_block` | Color localization followed by open, approach, descend and close | No lift, placement, target tracking or independent grasp verification |

See the [block-picking workflow](pick-block.md) for modes and state.

## Parameters versus configuration

`apps.run` receives per-task business arguments such as color, station and explicit step. AppContext loads persistent defaults and optional user overrides; these are not model-selected task parameters.

```bash
agentic app config pick_block
```

Apps cannot call other Apps. Compose them in an outer policy. Each SDK call inside an App is scheduled independently rather than hiding the entire App inside one opaque operation.

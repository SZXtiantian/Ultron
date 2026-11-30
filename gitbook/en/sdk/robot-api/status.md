# sdk.robot.status

ROS discovers nodes; mock returns synthetic position. Discovery alone does not certify device health.

## Call

```python
def status() -> Call[StatusResult]:
    ...
```

Effect: Read/compute; no actuator command.

Default operation deadline: 30 seconds; bounded by the total task deadline.

## Parameters

No parameters.

## Returns

`StatusResult`; fields follow the success contract.

| Field | Type | Required in | Constraints |
| --- | --- | --- | --- |
| `backend` | `"ros" / "mock"` | variant 1, variant 2 | — |
| `simulated` | `boolean` | variant 1, variant 2 | — |
| `read_only` | `true` | variant 1 | — |
| `nodes` | `array[array[string]]` | variant 1 | — |
| `discovery_seconds` | `number` | variant 1 | minimum=0 |
| `position_m` | `number` | variant 2 | — |

Read SDK result attributes and index dictionary-valued fields. Optional backend attributes may be None. Inspect catalog output_schema for complete nested shapes.

## Example

Example coordinates and targets illustrate syntax, not authorization for real motion; use actual model/feedback and explicit targets.

```python
async def main(sdk, apps):
    return await sdk.robot.status()
```

## Errors

Contract-declared common and primary errors: `arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[Error model](../../reference/errors.md) · [SDK overview](../overview.md)

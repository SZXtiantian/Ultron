# sdk.system.sleep

Monotonic wait with no device resource. Default operation deadline is seconds+5, bounded by the task deadline. This is not hard real-time; acquisition and scheduling add latency between sensor exposures.

## Call

```python
def sleep(seconds: float) -> Call[SleepResult]:
    ...
```

Effect: Wait; no actuator command.

Default operation deadline: seconds + 5 seconds; bounded by the total task deadline.

## Parameters

| Parameter | Type | Default | Constraints |
| --- | --- | --- | --- |
| `seconds` | `number` | required | minimum=0; maximum=3600 |

## Returns

`SleepResult`; fields follow the success contract.

| Field | Type | Required in | Constraints |
| --- | --- | --- | --- |
| `requested_seconds` | `number` | all results | minimum=0; maximum=3600 |
| `elapsed_seconds` | `number` | all results | minimum=0 |
| `clock` | `"monotonic"` | all results | — |

Read SDK result attributes and index dictionary-valued fields. Optional backend attributes may be None. Inspect catalog output_schema for complete nested shapes.

## Example

```python
async def main(sdk, apps):
    first = await sdk.robot.snapshot()
    delay = await sdk.system.sleep(5)
    second = await sdk.robot.snapshot()
    return {"first": first, "delay": delay, "second": second}
```

## Errors

Contract-declared common and primary errors: `arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[Error model](../../reference/errors.md) · [SDK overview](../overview.md)

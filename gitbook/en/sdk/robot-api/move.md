# sdk.robot.move

Synthetic backend only. The real ROS adapter does not register base displacement or navigation. Never present mock position as actual travel.

## Call

```python
def move(distance_m: float) -> Call[MoveResult]:
    ...
```

Effect: Motion request; physical effect depends on backend and permissions.

Default operation deadline: 30 seconds; bounded by the total task deadline.

## Parameters

| Parameter | Type | Default | Constraints |
| --- | --- | --- | --- |
| `distance_m` | `number` | required | minimum=-10; maximum=10 |

## Returns

`MoveResult`; fields follow the success contract.

| Field | Type | Required in | Constraints |
| --- | --- | --- | --- |
| `simulated` | `boolean` | all results | — |
| `position_m` | `number` | all results | — |

Read SDK result attributes and index dictionary-valued fields. Optional backend attributes may be None. Inspect catalog output_schema for complete nested shapes.

## Example

Example coordinates and targets illustrate syntax, not authorization for real motion; use actual model/feedback and explicit targets.

```python
async def main(sdk, apps):
    return await sdk.robot.move(distance_m=1.0)
```

## Errors

Contract-declared common and primary errors: `arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[Error model](../../reference/errors.md) · [SDK overview](../overview.md)

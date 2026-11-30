# sdk.robot.snapshot

Capture a fresh RGB artifact. ROS returns a JPEG path and metadata; mock returns synthetic metadata with image_available=false and no image file. A file path does not expose pixels to the model.

## Call

```python
def snapshot() -> Call[SnapshotResult]:
    ...
```

Effect: Capture artifact; no actuator command.

Default operation deadline: 30 seconds; bounded by the total task deadline.

## Parameters

No parameters.

## Returns

`SnapshotResult`; fields follow the success contract.

| Field | Type | Required in | Constraints |
| --- | --- | --- | --- |
| `simulated` | `boolean / true` | variant 1, simulated=true | — |
| `image_available` | `true / false` | variant 1, simulated=true | — |
| `artifact_id` | `string` | variant 1 | pattern="^[0-9a-f]{32}$" |
| `image_path` | `string` | variant 1 | — |
| `metadata_path` | `string` | variant 1 | — |
| `width` | `integer` | variant 1 | minimum=1 |
| `height` | `integer` | variant 1 | minimum=1 |
| `frame_id` | `string` | variant 1 | — |
| `topic` | `string` | variant 1 | — |
| `acquired_at` | `number` | variant 1 | — |
| `requested_at` | `number` | variant 1 | — |
| `received_age_s` | `number` | variant 1 | — |
| `encoding` | `"jpeg"` | variant 1 | — |
| `frame` | `string` | simulated=true | — |

Read SDK result attributes and index dictionary-valued fields. Optional backend attributes may be None. Inspect catalog output_schema for complete nested shapes.

## Example

Example coordinates and targets illustrate syntax, not authorization for real motion; use actual model/feedback and explicit targets.

```python
async def main(sdk, apps):
    return await sdk.robot.snapshot()
```

## Errors

Contract-declared common and primary errors: `arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[Error model](../../reference/errors.md) · [SDK overview](../overview.md)

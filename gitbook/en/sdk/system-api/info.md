# sdk.system.info

Read the Kernel host OS, machine architecture and Python version. Does not inspect memory, temperature, disk or installed packages.

## Call

```python
def info() -> Call[InfoResult]:
    ...
```

Effect: Read/compute; no actuator command.

Default operation deadline: 30 seconds; bounded by the total task deadline.

## Parameters

No parameters.

## Returns

`InfoResult`; fields follow the success contract.

| Field | Type | Required in | Constraints |
| --- | --- | --- | --- |
| `platform` | `string` | all results | — |
| `machine` | `string` | all results | — |
| `python` | `string` | all results | — |

Read SDK result attributes and index dictionary-valued fields. Optional backend attributes may be None. Inspect catalog output_schema for complete nested shapes.

## Example

```python
async def main(sdk, apps):
    return await sdk.system.info()
```

## Errors

Contract-declared common and primary errors: `arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[Error model](../../reference/errors.md) · [SDK overview](../overview.md)

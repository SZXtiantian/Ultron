# sdk.llm.chat

Accepts text messages and user messages with ordered content parts. Use `text`, `image_artifact` with a snapshot ID, or `image_url` with an HTTPS URL or base64 image data URL. Images go to the configured model. Snapshot references allow 4 MiB per image and 16 MiB per request. Inline data counts toward the 512 KiB SDK request limit. The response contains generated text and usage metadata.

## Call

```python
def chat(messages: list[dict[str, Any]], *, timeout: float | None = None) -> Call[ChatResult]:
    ...
```

Effect: Model request; no actuator command.

Default operation deadline: 90 seconds; bounded by the total task deadline.

## Parameters

| Parameter | Type | Default | Constraints |
| --- | --- | --- | --- |
| `messages` | `array[object]` | required | minItems=1; maxItems=64 |
| `timeout` | `number / None` | None | SDK-only keyword argument overriding the operation deadline; not a model request field |

## Returns

`ChatResult`; fields follow the success contract.

| Field | Type | Required in | Constraints |
| --- | --- | --- | --- |
| `content` | `string` | all results | — |
| `model` | `string` | all results | — |
| `usage` | `object` | all results | — |
| `finish_reason` | `string / null` | all results | — |

Read SDK result attributes and index dictionary-valued fields. Optional backend attributes may be None. Inspect catalog output_schema for complete nested shapes.

## Example

```python
async def main(sdk, apps):
    photo = await sdk.robot.snapshot()
    reply = await sdk.llm.chat([{"role": "user", "content": [
        {"type": "text", "text": "Describe the visible objects."},
        {"type": "image_artifact", "artifact_id": photo.artifact_id}
    ]}])
    return {"description": reply.content}
```

## Errors

Contract-declared common and primary errors: `arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[Error model](../../reference/errors.md) · [SDK overview](../overview.md)

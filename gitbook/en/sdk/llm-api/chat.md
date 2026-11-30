# sdk.llm.chat

Generate text from explicit role/content messages using the configured model and llm resource. No implicit file, image, Skill, history or configuration access. Returns content/model/usage/finish_reason; content is text, not schema-validated JSON. Output is not hardware feedback or operator authorization.

## Call

```python
def chat(messages: list[dict[str, str]], *, timeout: float | None = None) -> Call[ChatResult]:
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
    reply = await sdk.llm.chat([{ "role": "user", "content": "Explain a ROS node in one sentence." }])
    return {"text": reply.content}
```

## Errors

Contract-declared common and primary errors: `arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[Error model](../../reference/errors.md) · [SDK overview](../overview.md)

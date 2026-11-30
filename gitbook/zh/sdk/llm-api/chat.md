# sdk.llm.chat

- 调用：`await sdk.llm.chat(messages)`；可选 timeout 参数为该 SDK 调用期限，默认 90 秒。
- messages 是 1 至 64 个字典组成的列表，每项必须且只能有 role、content；role 为 system、user 或 assistant，content 为字符串。
- 用途：在任务中请求文字生成、分类或归纳。只发送当前任务已获得且有必要提供的文字；不自动读取文件、图像、App、Skill、历史对话或 Kernel 配置。
- 返回 content（字符串）、model（字符串）、usage（对象，供应商未返回时为空）、finish_reason（字符串或 null，供应商停止原因）。成功返回结构受目录 output_schema 校验；content 内的文字不是结构化 JSON，也没有内容 Schema 保证。生成脚本不能导入解析器或把模型输出当作可执行代码运行。
- 使用 Kernel 配置的模型服务和密钥，调用经过 llm 资源调度；模型未配置、网络失败或超时会报错。模型输出不能作为硬件反馈、批准或任务成功证据。
- 客户端生成任务脚本已经调用过模型；仅在任务本身需要文字处理时增加此调用，不为解释接口或重复规划而无条件调用。

## 调用

```python
def chat(messages: list[dict[str, str]], *, timeout: float | None = None) -> Call[ChatResult]:
    ...
```

效果：调用模型服务，不发送动作。

默认调用期限：90 秒；不能延长任务总期限。

## Parameters

| 参数 | 类型 | 默认值 | 约束 |
| --- | --- | --- | --- |
| `messages` | `array[object]` | 必填 | minItems=1; maxItems=64 |
| `timeout` | `number / None` | None | SDK 关键字专用参数，覆盖调用期限；不传给模型后端 |

## Returns

`ChatResult`；字段以成功返回契约为准。

| 字段 | 类型 | 必有条件 | 约束 |
| --- | --- | --- | --- |
| `content` | `string` | 所有返回 | — |
| `model` | `string` | 所有返回 | — |
| `usage` | `object` | 所有返回 | — |
| `finish_reason` | `string / null` | 所有返回 | — |

SDK 结果用属性读取；字典字段用索引。后端可选属性可能为 None。完整嵌套结构以当前 catalog 的 output_schema 为准。

## Example

```python
async def main(sdk, apps):
    reply = await sdk.llm.chat([{ "role": "user", "content": "Explain a ROS node in one sentence." }])
    return {"text": reply.content}
```

## Errors

契约声明的通用及主要错误：`arguments`, `backend_error`, `cancelled`, `result_contract`, `timeout`, `unknown_capability`.

[错误模型](../../reference/errors.md) · [SDK 概览](../overview.md)

# LLM SDK 接口

## llm.chat

- 调用：`await sdk.llm.chat(messages)`；可选 timeout 参数为该 SDK 调用期限，默认 90 秒。
- 每次调用接受 1 至 64 条消息。所有角色均可发送文本字符串，user 还可发送按顺序排列的文本和图像片段。
- 文本片段使用 `type="text"` 和 `text`。相机快照使用 `type="image_artifact"` 和 `artifact_id`。也可传入 `type="image_url"` 和 `image_url.url`，其值为 HTTPS 地址或内嵌的 base64 图像。
- 图像会发送给配置的模型。相机使用快照 ID，引擎在发送请求时读取对应图像。每张快照上限 4 MiB，整次附件上限 16 MiB。内嵌数据计入 SDK 请求的 512 KiB 限额。
- 返回 content（字符串）、model（字符串）、usage（对象，供应商未返回时为空）、finish_reason（字符串或 null，供应商停止原因）。成功返回结构受目录 output_schema 校验；content 内的文字不是结构化 JSON，也没有内容 Schema 保证。生成脚本不能导入解析器或把模型输出当作可执行代码运行。
- 使用 Kernel 配置的模型服务和密钥，调用经过 llm 资源调度；模型未配置、网络失败或超时会报错。模型输出不能作为硬件反馈、批准或任务成功证据。
- 客户端生成任务脚本已经调用过模型；仅在任务本身需要文本或图像理解时增加此调用，不为解释接口或重复规划而无条件调用。

```python
async def main(sdk, apps):
    photo = await sdk.robot.snapshot()
    reply = await sdk.llm.chat([{"role": "user", "content": [
        {"type": "text", "text": "Describe the visible objects."},
        {"type": "image_artifact", "artifact_id": photo.artifact_id}
    ]}])
    return {"description": reply.content}
```

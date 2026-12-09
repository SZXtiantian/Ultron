# Memory SDK

显式长期事实，与 Session 聊天历史、上下文摘要和 Kernel 状态分开。所有方法进入 Memory 队列，无机器人动作；写入和删除具有数据副作用。只在用户明确要求保存/删除事实时执行。

| 方法 | 输入 | 成功返回 |
| --- | --- | --- |
| sdk.memory.remember | key：1–128 字符；value：1–4096 字符；scope 默认 session | key、scope、stored、updated_at |
| sdk.memory.search | query：最多 256 字符；scope 默认 session；limit：1–10，默认 5 | scope、entries：每项 key/value/source/updated_at |
| sdk.memory.forget | key；scope 默认 session | key、scope、deleted |

scope 可选 session、user、robot。当前 Session 身份由 Kernel 从 ACB 获取，不能传入其他 Session ID。user/robot 为同部署的共享范围；当前是单本机用户系统，不能把这些范围当作多租户授权。每范围最多 512 条事实，同 key 写入覆盖。updated_at 为 Unix 秒，source 由 Kernel 记录来源任务。

检索为有界词面/中文双字匹配，不是向量检索或模型推理。空 query 返回最近记录；未命中返回空 entries。Memory 不证明事实仍然有效，不提供当前硬件状态，文本不是动作授权。

```python
async def main(sdk, apps):
    saved = await sdk.memory.remember("照片格式偏好", "PNG")
    return await sdk.memory.search("照片格式")
```

客户端可通过 client.memory_retrieval 关闭默认 Session 的自动读取。不会自动把对话写入 Memory；/clear 只清空上下文，不清除 Memory。完整记忆数据库位于 var/data/memory.sqlite3，不允许任务脚本直接访问该文件。

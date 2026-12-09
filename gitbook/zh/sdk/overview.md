# SDK 概览

SDK 是面向任务脚本和 App 的类型化 Python 接口。统一契约位于 `agentic/sdk/contracts.py`，领域 `client.py` 和 `types.py` 由 `deploy/generate_sdk.py` 生成。文档中的参数/返回表依据契约版本 5；实际后端支持以 `agentic sdk list` 为准。

## 领域

| namespace | 用途 |
| --- | --- |
| [sdk.robot](robot-api/README.md) | 通用感知、反馈、运动学、机械臂/关节/夹爪控制 |
| [sdk.system](system-api/README.md) | 主机信息、单调时钟等待 |
| [sdk.llm](llm-api/README.md) | 显式消息的模型文字生成 |
| [sdk.memory](memory-api/README.md) | 显式事实的 remember/search/forget；默认 Session 隔离 |

SDK 不包含木块业务检测、抓取步骤、通用文件访问、任意进程执行、真实导航接口。`apps.run` 属于执行层，不是 Kernel SDK。

## 调用与结果

```python
async def main(sdk, apps):
    photo = await sdk.robot.snapshot()
    return photo
```

领域方法先产生类型化 Call，await 时提交并等待，成功返回对应结果类型。用 `photo.image_path`、`plan.id` 读取属性；可选字段可能为 None。App 字典与结果中的字典字段仍用索引读取。执行层会把最终结果转换为 JSON。

失败抛出 `AgenticError`，不会返回一个所有接口共用的 `ok/result` 包装。任务/操作记录中的 ok 和 state 与 SDK 成功返回值不是一回事。

## 独立提交与依赖

```python
async def main(sdk, apps):
    host = await sdk.submit(sdk.system.info())
    photo = await sdk.submit(sdk.robot.snapshot())
    return {"host": await sdk.wait(host), "photo": await sdk.wait(photo)}
```

| 方法 | 输入 | 返回 |
| --- | --- | --- |
| `await sdk.catalog()` | 无 | 当前能力描述列表 |
| `await sdk.submit(call, after=[], timeout=None)` | 本轮类型化 Call、前序句柄、可选期限秒数 | `Operation[T]` 句柄 |
| `await sdk.wait(handle)` | 同一个 SDK 提交的句柄 | 对应类型 `T`，失败抛错 |

每个 Call 只能提交一次。需要先后顺序时传 `after=[previous]`；前序失败则依赖调用 blocked。资源冲突仍串行，无冲突的已提交调用才可能并行。不能使用字符串式 `sdk.call` 或 `sdk.submit("robot.snapshot")`。

多个 ACB 共用调用级调度器。Kernel 的调度单位是每次 SDK 提交，见[调度](../kernel-modules/scheduler.md)。

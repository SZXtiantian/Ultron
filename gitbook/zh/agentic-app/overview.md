# 如何使用 App

App 是开发者编写的可执行 Python 代码。Skill 介绍用途与参数，客户端决定是否调用；真正执行的是 `main.py`，不是 Skill 文本。

```python
async def main(sdk, apps):
    return await apps.run("inspect_station", station="station-a")
```

也可以绕过模型规划：

```bash
agentic app run inspect_station --args '{"station":"station-a"}'
```

## 内置 App

| App | 用途 | 不包含的能力 |
| --- | --- | --- |
| `inspect_station` | 查询机器人状态并采集当前位置图像，附带站点标签 | 不导航、不判断异常、不验证到达站点 |
| `pick_block` | 颜色定位，张开夹爪、移动到目标上方、下降、闭合 | 不抬升、不放置、不跟踪移动目标、不独立确认抓取成功 |

[抓木块流程](pick-block.md)说明其模式、状态和时效。

## 任务参数与持久配置

`apps.run` 接收本轮业务参数，如颜色、站点和显式步骤。持久参数由 AppContext 加载 App 默认值和用户覆盖，不作为模型自由填写的任务参数。查看配置：

```bash
agentic app config pick_block
```

一个 App 不调用另一个 App；跨 App 组合由外层任务脚本完成。App 内部每个 SDK 调用分别经过 Kernel 调度，不把整个 App 锁成一个不可见的大操作。

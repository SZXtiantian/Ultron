# System SDK 接口

输入与返回结构由当前能力目录的 Schema 校验。该领域目前只有主机信息与等待，不提供任意文件、进程、网络或配置修改接口。

## system.info

- 调用：`await sdk.system.info()`；无参数。
- 用途：查询 Agentic Kernel 所在主机的操作系统、CPU 架构和 Python 版本。
- 返回：platform（如 Linux）、machine（如 aarch64）、python（版本字符串）。
- 只读；不查询磁盘、温度、内存或软件包，不执行命令，不访问文件，也不控制硬件。这些扩展能力目前没有实现。

```python
async def main(sdk, apps):
    info = await sdk.system.info()
    return info
```

## system.sleep

- 调用：`await sdk.system.sleep(seconds)`；需要显式调用期限时，使用 `handle = await sdk.submit(sdk.system.sleep(seconds), timeout=seconds+5)`，再 `await sdk.wait(handle)`。
- seconds 是 0 至 3600 的有限数值，单位秒，不接受布尔值。使用单调时钟等待，经过 Kernel 调度但不占用设备资源，不阻塞其他独立调用；受任务总期限和调用超时约束。
- 返回 requested_seconds、elapsed_seconds 和 clock="monotonic"。表示等待指定时长，不保证硬实时触发，也不保证两次传感器曝光时间恰好相差该时长；采集与调度还有额外耗时。
- 组合任务需要在两次操作之间暂停时，可以把该调用放在两者之间。无需导入 asyncio 或 time。

```python
async def main(sdk, apps):
    first = await sdk.robot.snapshot()
    delay = await sdk.system.sleep(5)
    second = await sdk.robot.snapshot()
    return {"photos": [first, second], "delay": delay}
```

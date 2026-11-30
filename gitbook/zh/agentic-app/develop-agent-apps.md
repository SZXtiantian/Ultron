# 开发 App

## 目录与入口

App 采用平铺目录，ID 为小写字母开头、后续小写字母/数字/下划线，最多 64 字符。加载器拒绝符号链接、越界路径和嵌套 App 调用。

```text
apps/
└── read_host/
    ├── app.toml
    └── main.py
skills/app/
└── read_host/
    └── SKILL.md
```

`app.toml`：

```toml
id = "read_host"
description = "Read Kernel host information; does not control hardware."
parameters = []
```

`main.py`：

```python
async def run(sdk):
    info = await sdk.system.info()
    return {"platform": info.platform, "machine": info.machine}
```

调用脚本：

```python
async def main(sdk, apps):
    return await apps.run("read_host")
```

App 参数名必须与 Manifest 一致，必填和可选列表不能重复。`context` 为执行层保留注入参数。

## AppContext

需要配置或私有状态时，在入口增加 `context=None`：

```python
async def run(sdk, context=None):
    settings = context.config()
    return {"settings": settings}
```

| 方法 | 用途 |
| --- | --- |
| `config()` | 加载、合并和校验当前 App 设置，返回字典 |
| `save(key, value)` / `load(key)` | 用 32 位十六进制 key 保存/读取 `var/data/apps/<id>/<key>.json` |
| `artifact(path)` | 检查部署根目录内 `var/data` 的现存文件，大小不超过 16 MiB |

AppContext 属于受信任执行层辅助对象，不是 Kernel SDK 或模型工具。配置在导入 App 代码前先校验；App 自身仍需检查跨字段和业务条件。返回结果必须能转换为有限 JSON。

## 开发边界

App 可以实现循环、图像/点云处理和业务状态机，不受生成脚本 AST 子集约束。硬件访问通过 SDK，不直接发布 ROS 命令。不要把模型建议或缓存目标当作新鲜反馈，不在失败后自动重试动作。添加 App Skill 后重开客户端；在源码中增加内置 App 时还需更新打包资源和安装清单，当前不提供 App 包管理器。

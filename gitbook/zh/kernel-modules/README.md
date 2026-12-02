# Kernel 模块

Kernel 不负责自然语言对话或生成业务代码，负责接收 SDK 操作、调度并记录后端执行。

| 模块 | 责任 |
| --- | --- |
| `bootstrap.py` | 选择后端，装配服务和能力目录 |
| `runtime.py` | 组装 Kernel 实例、启动/关闭生命周期 |
| `server.py` | Kernel 进程入口、根目录独占与 endpoint 文件 |
| `gateway.py` | loopback RPC、身份认证、任务与调用路由 |
| `catalog.py` | 登记能力，关联契约、资源、后端处理函数 |
| `tasks.py` | ACB 注册表、多任务准入、期限、取消与持久化 |
| `scheduler.py` | 操作依赖、确认、资源锁、超时和结果状态 |
| `resources.py` | 按资源名取得互斥锁 |
| `permissions.py` | 运动许可和操作者确认 |
| `operations.py` | 操作数据结构和终态 |
| `events.py` | 追加记录操作生命周期事实 |
| `services/` | robot、system、llm 领域处理与资源策略 |

SDK 的领域方法不直接导入 ROS。调用经过 protocol → gateway → scheduler → service → adapter；服务内部不再调用公共 SDK，避免重复调度。

原型中的 memory、world_model、tool、skill_library 等名字并不对应当前同名 Kernel 模块；不要据此推断已实现的能力。当前结构以此表和源码为准。

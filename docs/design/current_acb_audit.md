# 现场源码审计
基线为 main 的 a15e005ab361a9215cb9685085cbd93c71b0f206。部署目录下的 src/Ultron 才是 Git 工作区。已有 LADDER 改动覆盖 config、kernel/bindings、kernel/bootstrap、sdk/contracts 和 sdk/robot/{client,types}，另有未跟踪的 adapters/robot_ladder.py。部署配置、设备进程和运行记录独立于源码。

| 入口或组件 | 当前行为与升级需要 |
|---|---|
| README、gitbook、pyproject.toml | Python ≥3.10，3.10 依赖 tomli，测试使用 unittest。client/package.json 用 tsc 与 node:test。 |
| client/src/conversation/index.ts、knowledge/index.ts | TUI 按轮收集目录、解析模型决策并验证脚本，通过 execution/service.py 的私有 JSONL 连接提交。 |
| execution/runtime.py、planner.py、policy.py | Python 自然语言路径也会规划。plan 调用目录和模型，validate 限制 AST、作用域和 await。Worker 的 sdk/client.py 提供按任务授权的领域方法，不适合作为管理通道。 |
| kernel/server.py、runtime.py、gateway.py | Daemon 锁定单个部署根目录，创建 Scheduler、Tasks 和模型服务，通过回环 RPC 区分管理凭证和 Worker 凭证。 |
| kernel/tasks.py | submit 以 conversation/request 和源哈希去重，写 policy.py、配置快照、提交账及 acb.json，随后启动 run 协程。run 在前驱满足并取得 Worker 配额后通过 processes.run 启动 execution/worker.py，登记 pid。 |
| finish / cancel | finish 终止子进程，close_task 回收 Operation，释放 App scopes，再写 result.json、operations.json 和 acb.json。清理失败独立于业务结果。cancel 撤销执行并触发收尾。 |
| 重启与事件 | 初始化时将磁盘非终态标为 interrupted，隔离最近运动资源。var/log/tasks.jsonl 追加历史，但 RPC 只暴露最近 2000 条的窗口。 |
| kernel/scheduler.py、operations.py、models.py | 每个 SDK Operation 带 task_id、source_node、app_call，资源依赖、确认、超时与隔离由 Kernel 管理。Models 的进程与队列独立于 Policy Worker。 |
| execution/compiler.py | compile_policy 生成带行列、guard、控制流和近似变量依赖的语句图。Tracer 将真实分支写回 Kernel。一个语句可包含多个能力，语句图不能直接充当能力 DAG。 |
| execution/apps.py、app_config.py、apps、skills | 仅加载平铺可信 App 和非可执行 Skill。pick_block 有预抓取观测、步骤持久化和夹爪反馈，旧 execute 明确返回 lifted/placed/grasp_verified=false。 |

原有控制块随一次脚本结束。缺少跨执行的目标、租约、证据归属和版本历史，Python 正常返回也不能证明物理效果。

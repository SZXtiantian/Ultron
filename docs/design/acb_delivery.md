# Ultron Next 交付报告

远程源码在 `/root/ultron-ladder-native/src/Ultron`，基线为 `main@a15e005ab361a9215cb9685085cbd93c71b0f206`。本次变更留在工作区供审查。测试在独立的临时部署根目录运行，现场 Daemon、设备配置和真实机器人均未用于测试。

## 验收结果

输入“把桌面上的胡萝卜和勺子都放进白色盘子。”创建了一个父 ACB。测试用本地 HTTP 服务返回确定性的规划响应，用可反馈物体位置和抓取失败的模拟设备产生彩色三维点云。夹取、抬升、跟踪、释放、验收及局部重试执行的是仓库中的 `pick_block`。RPC、模型进程、Compiler、Worker、SDK、资源调度和 SQLite 写入均经过正常入口。

| 场景 | 规划次数 / Sub-ACB 数 | 结果 |
|---|---|---|
| 两物体首次抓取成功 | 1 / 1 | 父任务通过验收 |
| 勺子首次未夹起，App 重新定位后夹起 | 1 / 1 | 同一 Worker 内完成局部恢复 |
| 勺子首次和局部重试均未夹起 | 2 / 2 | v1 交接。对账确认胡萝卜已放好、勺子可以重试后，v2 只处理勺子。最终重新观测两个目标。 |

第三个场景中，胡萝卜抓取 1 次、勺子抓取 3 次。两个执行 Worker 的 Kernel 终态都是 `succeeded`，对应业务结果分别为 `HANDOFF_REQUIRED` 和 `COMPLETED`。另有两次只读 Kernel Task，分别用于交接对账与最终复验，不计为新的 Policy revision 或 Sub-ACB。测试还直接检查模拟世界中的夹持状态、两个物体的高度和白盘几何范围。交付的 ZIP 含 summary.json、experience.json、candidate.json 及按 Artifact ID 索引的点云和元数据。

## 完整 E2E 时序

```mermaid
sequenceDiagram
    participant U as TUI / Python
    participant D as Daemon Gateway
    participant A as Parent ACB / Agent
    participant S as SQLite
    participant P as Planner / Compiler
    participant K as Kernel Tasks
    participant W as Worker / pick_block
    participant R as SDK / Scheduler / 模拟桌面
    U->>D: 目标、会话、请求键
    D->>A: acb_create
    A->>S: 幂等创建，取得 attempt / epoch
    A->>P: 原目标、App、Skill、能力和预算
    P-->>A: 完整 Policy v1、验收条件、能力 DAG
    A->>S: 保存源码、DAG、Sub-ACB 1、派发意图
    A->>K: 固定请求键提交 v1
    K->>W: 启动任务凭证隔离的 Worker
    W->>R: 胡萝卜抓取、抬升、转移、释放、重观测
    R-->>W: 放置点云证据
    W->>R: 勺子抓取、局部重试
    R-->>W: 两次抬升后物体仍在原位
    W-->>K: 停止后续语句，返回 handoff 和两份 App 回执
    K-->>A: Task 终态、Operation、回执、节点轨迹
    A->>S: 归档 Sub-ACB 1 和胡萝卜证据
    A->>K: 提交只读对账 Policy
    K->>R: 经 Worker 观测关节、末端、夹爪、场景及目标
    R-->>A: 已完成及可重试的绑定，经 Kernel 报告返回
    A->>P: 仅规划剩余勺子任务
    P-->>A: Policy v2、DAG v2
    A->>S: 同一父记录下创建 Sub-ACB 2
    A->>K: 提交 v2
    K->>W: 启动新 Worker
    W->>R: 勺子抓放，复核释放位置
    K-->>A: 完成报告和证据
    A->>K: 请求两个目标共存的只读复验
    K-->>A: 两份带新点云引用的验收结果
    A->>S: 记录证据、决策、SUCCEEDED
    U->>D: acb_export / acb_candidate
    D-->>U: 经验包、待审核候选
```

## 架构和迁移

原架构从一次脚本建一个 Kernel 记录，Worker 退出后收尾。Kernel 重启会隔离未确认的运动资源并中断旧执行。新的父记录跨越子执行终态；子执行继续由原有 Tasks 和 Scheduler 管理。逐模块审计及上游源码、SHA、许可证、依赖和未采用的组件见[现场审计](current_acb_audit.md)及[开源迁移评估](open_source_migration.md)。

| 来源 | 适配机制 | Ultron 实现 |
|---|---|---|
| LightAgent persistent/store、execution、execution_contracts、ledger | SQLite 写事务、记录版本、事件游标、租约栅栏和预算预占 | 打开 WAL，父子关系带外键，子版本有唯一约束。事件和对应状态同事务提交，模型和子任务共用父级限额。 |
| DBOS _core、_sys_db、_recovery | 保存步骤输出、恢复检查点和幂等接管 | 恢复已保存的规划，按 Kernel 提交账找同一执行。断点缺回执时停止自动派发。 |
| Kinex code-as-skill/library | 版本化能力、来源、验证记录 | 每个 revision 保留 App 版本和 Skill 内容指纹，经验导出关联实际执行。 |
| ArgusAgent manager/skill_review、wiki/promote | 独立审核及保守的适用范围 | 候选默认 TASK / PENDING，审核人与工程执行者分离，范围支持 ROBOT、VERTICAL、GLOBAL。 |
| DynaHarness 公开设计 | App 局部预算、效果验证和交接 | Manifest 和可信 App 回执。指定源码仓库访问失败，未迁入其代码。 |

## 数据结构和恢复边界

| 记录 | 关键字段、约束和用途 |
|---|---|
| Parent ACB | acb_id、conversation_id、request_id、original_goal、acceptance_criteria、agent_id、status、desired、agent_phase、revision、owner、attempt_id、agent_epoch、lease_until、heartbeat_at、deadline、budget/spent、current_policy_revision、current_execution_id、verified_progress、memory_ref。会话内请求键唯一，重复键与不同载荷冲突。 |
| Sub-ACB | sub_acb_id、parent_acb_id、policy_revision、generated_by、execution_attempt、execution_epoch、kernel_task_id、checkpoint、source、artifact、planning_inputs、report、status、outcome、observation_history。每个父任务的 revision 唯一；原始执行和只读观测各有 Kernel ID。 |
| Events / Memory | 事件含父 ID、单调 sequence、时间、类型和负载。游标按父查询，跨父任务的序号可有空档。Memory 保存 episode、decision、evidence，证据能定位到 Kernel Task、App、源码节点和采集 Artifact。SQLite schema v2 可从 v1 迁移。 |

Daemon 启动时恢复可运行父任务。每次接管更换 attempt 和 epoch，逻辑 agent_id 保持稳定。过期持有者不能提交规划结果或派发新任务。派发前先保存意图，再使用固定请求键提交；若崩溃落在两种持久存储之间，仅在找到权威 Kernel 回执后才重新附着。执行中的取消先交给 Kernel 清理，隔离资源或无法确认停止时转入 WAITING_HUMAN。暂停的安全边界是一版完整 Policy 的结束处。

## 编译和执行证据

`compile_policy(source)` 继续服务旧调用方。`compile_artifact(source, capabilities, apps)` 复用校验后的 AST 和语句控制流，按能力调用生成带输入输出元数据、源码位置、guard、队列、资源范围、局部重试、前置条件和效果的 IR。赋值参与依赖传播，App 内部控制周期和重试不展开。data、control 和 order 边始终指向后生成的节点，资源冲突仍交由 Scheduler 处理。

执行 DAG 是追踪图。Worker 保留 Python 短路、比较链、分支、return 和显式 SDK submit 的执行语义，回报能力节点的实际状态。JOIN_ALL/JOIN_ANY 和 AFTER_SUCCESS/AFTER_TERMINAL/ON_ERROR 是就绪判定语义；普通 Python 顺序语句生成保守的 AFTER_SUCCESS 边。现有 Kernel Operation Graph 继续记录真实 Operation 依赖、批准、资源与结果。

父 Agent 只接受受信 App 的验证回执，并将证据引用与同一 Task、App 和源码节点实际成功的观测 Operation 核对。Policy 自行返回成功字典不能晋升父任务。对账 Worker 的能力限制由 Gateway 强制执行。自动重规划仅接纳已检查的、参数可解析的剩余 App 调用。

## 接口和使用方法

```python
from agentic.config import Config
from agentic.sdk import acb_client

client = await acb_client(Config(root), conversation_id="demo")
parent = await client.acb_create(goal, request_id=request_id)
events = await client.acb_events(parent["acb_id"], cursor=0)
children = await client.sub_acb_list(parent["acb_id"])
bundle = await client.request("acb_export", acb_id=parent["acb_id"])
```

管理接口包括 acb_create/read/list/update/pause/resume/cancel/events/export/candidate 及 sub_acb_read/list。运行时校验定义在 acb/contracts.py。验收条件可在创建时明确给定，或由首轮规划提出并持久化。更新验收条件需要原 revision 且尚未启动规划。超出 RPC 单帧限制的经验包返回私有 JSON 文件引用。Worker 无管理凭证。低层 `runtime.task(config, script=...)` 保留直接 Policy 语义。显式 plan_only 继续使用原预览路径。

## 代码变更清单

| 范围 | 新增或修改的文件 |
|---|---|
| 父子持久执行 | agentic/execution/acb 下的 __init__.py、adapter.py、agent.py、client.py、contracts.py、events.py、lease.py、ledger.py、manager.py、memory.py、reconciliation.py、store.py |
| 规划、编译、App 及运行入口 | agentic/execution 下的 app_config.py、app_contract.py、apps.py、compiler.py、dag.py、planner.py、runtime.py、service.py、worker.py |
| Daemon 与 SDK | agentic/kernel 下的 gateway.py、models.py、processes.py、runtime.py、services/robot_resources.py；agentic/sdk/__init__.py；agentic/adapters/llm 下的 completions.py 和 worker.py |
| 闭环转移 | apps/pick_block 下的 app.toml、main.py、transfer.py；skills/app/pick_block/SKILL.md；pyproject.toml 的打包清单 |
| 客户端与测试 | client/src/commands/index.ts、client/src/conversation/index.ts、client/tests/client.test.mjs、tests/test_acb_recovery.py、tests/test_persistent_acb.py |
| 设计及报告 | docs/design 下的 current_acb_audit.md、open_source_migration.md、target_acb_architecture.md、acb_delivery.md |

## 测试命令

```bash
/opt/conda/bin/python -m unittest discover -s tests -v
/opt/conda/bin/python -m unittest discover -s tests -p test_persistent_acb.py -v
/opt/conda/bin/python -m unittest discover -s tests -p test_acb_recovery.py -v
cd client
npm ci --ignore-scripts --no-audit --no-fund
npm test
```

远程 Python 3.10.22 全量回归 126 项通过。改动前 104 项中有 1 项报错，原因是现场 LADDER 新增的方法未包含在通用资源映射中。本次为 pixel_to_base 和 move_tip 补齐与现场适配器一致的映射。其中一项在模拟运动 Operation 成功而 Worker 尚未返回时强制终止独立测试 Daemon 进程。新 Daemon 从同一部署根启动，旧任务为 interrupted，父 ACB 进入 WAITING_HUMAN，Kernel 仍只有一条动作任务记录。远程 Node 24.16.0 编译通过，27 项客户端测试通过。Python 的单文件命令用于重跑相应测试组。进程间模型调用使用本地 HTTP stub。恢复注入覆盖规划前、已生成未提交、执行中、提交回执缺失、效果发生但结果缺失、并发接管、旧 epoch 写入及取消清理失败。

## 限制与下一阶段

- 本次验收使用有已知桌面标定的模拟场景。规划 stub 已知两种颜色对应的目标和盘内放置点。任意餐具识别、在线识别盘面、开放场景避障、真实模型规划质量和硬件抓取可靠性均待独立验证。
- 无可信验收器的旧 App 仍可执行；验收证据不足时父 ACB 会等待人工。未知分支或动态绑定的物理操作中断后也可能需要人工检查。显式声明验收条件可降低自然语言目标分解遗漏的风险。
- 当前预算、租约和存储面向单机 Daemon。模型 usage 缺失时保留保守的 token 预占。物理独占、运动确认和资源隔离沿用 Kernel。未实现跨机共识、按 DAG 节点原生派发或自动发布 Skill。
- 本轮不需要改写 kernel/tasks.py、scheduler.py、operations.py 或 sdk/contracts.py。进一步缩小“已记派发意图但缺回执”的人工处理窗口，可优先给 Kernel 增加按请求键查询的稳定公开接口，并将提交账和任务记录做原子持久化。下一阶段应先用录制 RGB-D 对验收器做离线误判测试，再在授权、独立配置的硬件环境验证中断和停止反馈。

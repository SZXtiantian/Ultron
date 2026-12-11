# Ultron 原生 Agent 与 Kernel 执行

## 工作树与变更边界

开发基线是远程工作树 `/root/ultron-ladder-native/src/Ultron` 的 `main@a15e005ab361a9215cb9685085cbd93c71b0f206`。开始时 `git status --porcelain` 有 54 条记录。已跟踪文件的工作树内容、未跟踪的 ACB 目录、LADDER 绑定和测试共同构成基线。Windows 工作副本与远程对应文件逐项比较后开发，发布每个文件前再次比较远程原始字节。

公共分支 `15876178370f15ca478bf089b6ee725d8f44062b` 相对上述提交变动 5 个文件，涉及两份 README 和三份图片。运行时代码以用户工作树为准。测试使用独立 runtime 根目录和模拟设备 socket。

## 基线审计

| 入口或组件 | 实际基线 | 当前执行路径 |
|---|---|---|
| Conversation、Daemon、Python SDK | TUI 的 task 模式通过 service 创建父记录，Python 端可直接提交脚本 | 路由已有任务时可查询、修订、暂停、恢复、取消。显式创建仍有独立的幂等键 |
| 持久化 ACB | SQLite 主记录、子执行记录、lease、epoch、事件游标和预算已存在 | 新任务只创建主记录。旧表可读取历史。每次 Policy 和 DAG 修订以当前 ACB 的事件保存 |
| 首轮推理 | Models 自行申请资源并启动 Provider 进程，模型日志可缺失 ACB ID | SDK、客户端和 Agent 的推理使用同一 Scheduler Operation。流式分片和 Provider 子进程属于该 Operation |
| 规划 | 基线 ExecutionAgent 在启用视觉时主动拍照、生成 rubric、选点，之后生成 Policy | 一个通用启动指令、已注册 SDK 描述、目标和运行历史构成上下文。调用、批次和参数源自模型输出 |
| 编译与执行 | AST 验证和 Source Graph 已存在，完整脚本由 Worker 运行 | 受限 AST 降为带变量引用和 Guard 的指令图，Kernel 推进 READY 节点。已安装 App 可在受限凭据的子进程内调用 SDK |
| LADDER | adapter 把 RGB、深度反投影、指尖位姿、夹爪和笛卡尔动作绑定到注册能力 | 相同驱动和评分器。相机 artifact 可传输至多模态模型。模型调用计入同一预算 |
| App、Skill、Memory | 已有 App 清单、SDK 合约、平铺 Skill 目录和 SQLite 记忆服务 | 已安装 App 按清单注册。Skill 搜索返回标识，加载时读取正文。任务经历可检索、导出、生成待评审候选 |

## 系统架构

```mermaid
flowchart TB
    U[用户 / TUI / Python SDK] --> D[Daemon / Conversation]
    D --> A[ACB 与 SQLite 事务]
    A --> P[Planning Agent 上下文]
    P -->|首次与后续推理、直接工具调用| O[Kernel Operation]
    P -->|Code-as-Policy| C[Embodied Compiler]
    C -->|输入引用、Guard、依赖、源位置| G[Kernel TaskGraph]
    G -->|READY 系统调用| O
    O --> S[既有 Scheduler / admission / permissions]
    S -->|注册的队列与资源| M[模型 Provider 进程]
    S --> H[相机 / 机械臂 adapter]
    S --> E[已安装 App 的隔离进程]
    E -->|限于该调用的 SDK 凭据| O
    S --> K[能力目录 / Skill / Memory]
    M --> R[Operation 结果与证据]
    H --> R
    K --> R
    R --> G
    G -->|图结束或关键失败| P
    P -->|同一 ACB 提交修订| G
    A --> X[经验导出 / 待评审候选]
    R --> A
```

## ACB、推理和恢复

ACB 保存任务及会话 ID、原始目标、当前目标、约束、期望状态、生命周期状态、Agent phase、turn、epoch、lease、请求预算与预留、Policy 和 graph revision、输入输出绑定、Operation 引用、验证进度、证据及记忆引用。保留历史主记录标识和字段名，使已有数据库可以继续读取。SQLite 的写事务、版本检查和事件序号用于并发控制。模型待结算用量占用原预留，收到可核对的用量后才结算。

每个模型响应通过 SYSTEM_CALL、POLICY_SUBMIT、POLICY_REVISE、WAIT、ASK_USER、COMPLETE 或 ABORT 表达决定。并发调用结果按 call ID 返回。ACB 只保存工具可见结果和模型对外的答复。上下文超过限制时保留最近记录和可再读取的 Operation ID，完整的输入、输出和事件留在数据库。

Kernel 在 SDK 调用入队和实际派发前校验归属、epoch 和图版本。绑定声明决定队列，`robot.set_gripper` 使用 manipulation。规划模型完成即释放模型容量。App 通过每次调用独立的凭据回到同一 Kernel，资源范围由原有 scope 管理。

## 可执行图

`native_ir.compile_graph` 使用原有验证器与源位置，降低常量、变量绑定、容器访问、表达式、短路条件、分支、显式提交、等待和 return。普通副作用保持执行顺序，显式提交产生可并行节点。TopologicalSorter 校验静态拓扑。每个节点记录输入引用、依赖、Guard、调用的能力描述和相应资源。未执行的分支进入 SKIPPED。

TaskGraph 保存 dependencies、dependents、waiting、ready、states 和 cache。节点完成时只释放其后继。纯计算在 Kernel 内求值，设备和模型调用交给 Scheduler。失败记录返回原始 Operation ID、已解析结果和快照。图修订比较图与状态版本、结构签名、依赖、条件、能力版本，保留匹配的完成结果和 READY 输入。修改 RUNNING 节点或存在未核清的 UNKNOWN 时拒绝覆盖。旧版物理记录保留在日志。恢复时读取持久化 Operation 结果，可重建尚未落盘的节点完成状态。

## 空间证据与效果

`evidence.bind_targets` 接受已有图像、命名区域与像素，检查区域边界，用配置的视觉模型复核对应关系，再通过注册的深度接口取基座坐标。绑定附带采集时间和来源 Operation。这种复核仍有视觉识别误差。LADDER 的深度驱动拒绝已过期帧。

LADDER 的夹爪反馈区分指令完成、达到目标开度和持物事实。其 adapter 声明的物理契约在闭合后跟踪未确认的持物状态。Agent 可选同轴检查运动或直接取证。横向搬运需要在闭合后的新观测上确认持物。释放成功后清理该设备实例的状态。独立 Episode 的设备实例分开记账。整体目标的证据、动作是否执行、节点是否完成和官方评分分别保留。

## 实验边界

持物验证器会在同一个 ACB 的日志中查找闭爪前的同相机图像、当前闭爪的 Operation 和实测到位的检查运动。三者齐全时，它把动作前后两张图放在同一条模型 Operation 中，用目标实例的位移、与支撑面的分离以及与夹爪的关系判断。日志会记录两次采集和物理操作的来源。单张图像或序列仍有歧义时，验证结果可以是 UNKNOWN。该验证器目前依赖外部视觉推理，触觉或持物力传感器尚未接入 LADDER adapter。

能力目录公开目标区域的嵌套参数 schema，提交参数时复用同一份校验。Planning Agent 支持 action 或 type 决策标签。两个字段同时表达决策时须相符，json_object 等格式标记保留为元数据。受限编译器将本地嵌套字典的 get 调用编译为查表指令。完成观测图后提交下一段 Policy 只消耗修订预算，前一图含失败节点时才使用恢复预算。上述规则适用于所有任务与布局。

原生 Agent、编译器、持久化、系统队列、插件扩展和故障恢复均有可执行测试。模拟的 RGB-D 桌面夹取夹具使用测试 App，正式 LADDER 运行的 App 目录为空。官方评分取自 LADDER 输出的 results.yaml。单回合轨迹的设备服务时间和模型服务时间是 Operation 时长的和，并发时不等于墙钟时间。外部 Provider 的纯推理耗时无法从该日志单独分离。评测结果、完整视频和实测时序随交付目录提供。


## LADDER 原生观测与增量执行

普通 Agent 回合与 DAG 节点都经同一个 Kernel Scheduler。安装了 LADDER 绑定和 CPU 几何环境时，能力目录登记实例测量、截面抓取候选、路径净空、放置占用、推移候选和空间关系。对应 SDK 的帧、实例和单位约定见仓库的 Robot Skill。每个姿态命令占一个 Operation，设备内部插值的每一个 TCP 反馈在仿真运行目录的 tcp.jsonl 中。模型调用、图修订、恢复和尝试次数缺省为 null，deadline、token 上限、设备隔离和官方仿真步数继续生效。持久化的有限预算保持原有数值。

核对可见物理效果时，Kernel 允许明确的 Policy 条件分支读取负回执。需要满足物理前提的动作由设备约束和当前图的效果回执共同保护。目标未达到、证据不足和底层 RPC 结果未知分别进入对应的处理路径。条件分支可申请只读测量或有约束的检查动作。结果未知的设备命令保留隔离和操作记录。

增量修订以 graph_revision、state_revision、输入绑定和历史执行语义为基础。可显式用 preserve 将新节点映射到旧节点，或用 invalidate 排除失效节点。Kernel 检查新图中待执行操作是否依赖已经改变的测量。已命令的历史目标坐标可以作为传感器重新测量时的期望值。子目标的证据写入 ACB；同一设备后续派发物理动作时，已有事实会转为 NEEDS_RECHECK，并保留原始回执和使其需要复核的 Operation ID。

现有夹爪只报告开度。单张图像识别和 GrabCut 不能提供触力，也不能消除语义身份误差。单目可见表面的净空、重叠和高度测试都有遮挡盲区。是否达成 LADDER 任务由每一独立场景的官方评测结果决定。

LADDER 部署通过几何后端所在配置段的 `geometry_python` 选择包含 NumPy、OpenCV 和 SciPy 的解释器，通过 `kinematics_urdf` 指定已安装的 WX250S URDF。带关节遥测的相机记录可用于校核链末端与实际法兰。拟合通过后，抓取、净空、放置和推移候选可携带端点可达性诊断。求解只读公开观测并返回候选；运动由独立的机械臂 Operation 派发，物理效果仍由后续观测确认。

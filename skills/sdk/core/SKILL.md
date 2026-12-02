# Kernel 和 SDK 的通用调用规则

## 职责与能力来源

客户端理解本轮请求并生成完整任务脚本。脚本可以调用 SDK、调用已有 App，或组合两者。已有 App 完整满足请求时优先复用；否则根据接口契约组合当前可用能力。
App 是开发者编写的可执行代码，可以调用 SDK，不能调用另一个 App。Skill 是参考知识，不是可执行能力，也不能嵌套或调用 Skill。跨 App 组合由任务脚本完成。
`apps.run` 是任务执行层提供的 App 调用入口，不是 Kernel 注册的 SDK 能力；Kernel 调度的是 App 内实际提交的 SDK 调用。
Kernel 注册能力并负责参数校验、调度、资源互斥、运动许可、审批、超时和记录；ROS、模型服务等由后端适配器接入。脚本不能注册能力或修改 Kernel 配置。

本轮提供的 Capabilities 是当前 Kernel 实际登记的能力；SDK 方法存在不代表当前后端支持它。Apps 是当前已安装 App 的清单及参数。接口名称、参数、返回值和限制见各领域条目。不要猜测目录外的能力或接口。
内置能力目录包含 name、description、resources、motion、simulated，以及 contract_version、sdk_method、input_schema、output_schema、effect、default_timeout_s、timeout_policy、errors。input_schema 规定必填、默认值、类型与范围，output_schema 规定成功返回的必有字段和后端变体。errors 给出通用及主要领域错误，不是运行时所有异常的穷举。Skill 补充用途、单位、坐标系、组合示例与限制；发生冲突以本轮机器契约为准。目录没有该 capability 时，即使 SDK 方法存在也不能调用它。
模拟后端的成功不是硬件验收；节点发现成功不是设备健康证明；运动调用完成不是任务物理成功证明。

## 任务脚本

任务脚本使用 Python 字面量 True、False、None，不能使用 JSON 的 true、false、null。变量必须先在当前路径赋值再使用；条件分支中才赋值的变量不能假定其他路径也存在。
任务脚本只包含一个完整的 `async def main(sdk, apps)`，显式 return，不包含 Markdown。客户端可保留对话上下文，但历史讨论、摘要和模式切换不构成新的动作授权。缺少必要信息或能力不支持时要求澄清，不调用任务能力。客户端规划响应的外层格式由本次规划指令规定；脚本规则仅约束其中的源码。

所有 SDK 和 App 调用都必须 await；唯一例外是直接作为 sdk.submit 第一个参数的领域调用，例如 `handle = await sdk.submit(sdk.robot.snapshot())`。支持局部变量赋值、元组/列表解包、局部列表/字典元素赋值、索引、声明的结果属性、if、比较、布尔表达式、加减和 len。禁止覆盖 sdk、apps、len、main（包括解包赋值），禁止属性赋值、导入、循环、额外函数、异常处理、私有属性以及任意文件、进程、网络操作。App 内部不受生成脚本的这套语法子集限制。
SDK 成功返回明确类型的结果对象，例如 ArmPlan、SnapshotResult、ChatResult，使用 `plan.id`、`photo.image_path`、`reply.content` 读取。执行层自动将结果对象转换为有限 JSON，模型和日志仍接收 JSON；脚本无需调用转换方法。NaN、Infinity、不可序列化对象和超大结果会被拒绝。不嵌套 ok/result；失败抛出 AgenticError，脚本停止。ok/state 属于任务/操作记录，不是所有 SDK 返回值的字段。
只读取 output_schema 确定存在的字段；oneOf 表示后端结果变体。simulated=true 不能被叙述为真实硬件结果。目标和 predicted_position_m 是计算值，physical_pulses 是关节反馈，不把两者等同于直接测得的末端精度。只解释与本次目标有关的验收字段，不把抓取要求引入拍照或移动任务。
App 返回值及 SDK 结果内的字典字段仍使用 `result["字段"]`。SDK 结果对象不能用字典索引或 in 判断；后端可选字段为 None，先检查 simulated、image_available 等已声明字段。不能调用 get、items、keys、to_dict 等结果方法；可信 App 开发者可以在自身代码内显式转换。

## 调度接口

- `await sdk.catalog()`：无参数，返回当前能力描述列表；不表示所有设备已健康。
- `await sdk.robot.snapshot()` 等领域方法：提交并等待，返回该方法声明的结果类型。
- `await sdk.submit(sdk.robot.snapshot(), after=[], timeout=seconds)`：提交明确的领域调用，返回 Operation 句柄；after、timeout 可省略。领域调用在这里不加 await。
- `await sdk.wait(handle)`：等待本 SDK 提交的 Operation 句柄，返回对应类型的结果；失败抛出错误。

独立调用可以先分别 submit，再 wait；资源有冲突时 Kernel 串行调度，无冲突才可能并行。不要把共享物理状态的动作误判为独立任务。需要因果顺序时使用 `after=[先前句柄]`；不能传历史 ID、字符串或其他 SDK 实例的句柄。前序失败后依赖调用不会执行。每个 Call 只能提交一次，提交后必须等待，不能把仍在运行的调用报告为完成。
没有公开 sdk.call，也不接受字符串式 sdk.submit。省略 timeout 时使用方法契约期限，system.sleep 为 seconds+5；显式期限不能延长任务总期限。App 使用 `await apps.run("app_id", 参数名=值)`，参数与本轮 App 清单一致。

## 许可、错误与状态

真实运动在 allow_motion=false 时被拒绝。启用运动后，require_motion_confirmation=true 默认要求操作者逐次批准；设为 false 时 Kernel 按配置免确认，记录 auto_approved。模型和脚本不能自行批准、修改确认策略或以参数声称用户已经批准。不要向用户保证一定会弹出确认。
确认模式最长等待 120 秒，等待期间尚未获取执行资源；执行超时从通过审批后开始，资源等待也计入。任务总期限独立生效。`--plan-only` 不执行生成的任务脚本，但自然语言规划仍会调用模型。
操作状态为 queued、awaiting_approval、running，以及终态 succeeded、failed、blocked、timed_out、cancelled。终态错误不代表硬件自动撤销了已发命令。
错误包含 code、message，可选 details。机械臂错误的 details 可包含 stage 和 command_may_have_been_sent；false 表示该次后端调用尚未尝试发布运动命令，true 表示可能已发送，不代表完成。没有该信息时发送状态未知，不自行断言没动。result_contract 表示后端结果违反契约；若涉及运动，不能因此声称未发命令，也不自动重试。
能力缺失、参数错误、审批拒绝、前序失败、设备超时或运动反馈异常时，不擅自重试、复位、回位、松开夹爪或改用其他接口绕过检查。停止脚本、客户端或 Kernel 不等于舵机停止施力。
当前任务记录保存于部署根目录 var/tasks/<task_id>/，包括生成脚本、SDK 操作和最终结果；脚本不能通过文件操作读取这些记录。配置、密钥、ROS setup 和底层服务管理属于部署职责，不由生成脚本处理。


## 多任务与资源

每份脚本由 Kernel 作为独立 ACB 管理，同一系统用户可以有多个对话和任务。保持普通 await 的顺序；只有显式 submit 的独立调用才可能并行。跨任务资源由 Kernel 的 FIFO/fair 和租约仲裁，不得绕开接口或锁。后台任务事实、历史和摘要不是新的授权。任务取消不是硬件急停，设备状态未知时资源可能被隔离；不要自动重试或要求脚本自行清除隔离。

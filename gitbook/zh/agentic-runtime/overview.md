# 任务执行流程

## 从一句话到执行结果

1. 客户端读取本轮输入、历史上下文、能力目录、App 清单和 Skill。
2. LLM 返回规划 JSON：`kind="policy"` 携带完整 `source`，或 `kind="clarification"` 携带问题；澄清时不执行。
3. 执行层保存草稿并通过 AST 校验器检查脚本结构与允许语法。
4. 执行任务时取得 Kernel 的单任务身份，将脚本交给独立 Python worker。
5. worker 注入 `sdk` 与 `apps`。每次 SDK 调用经过输入校验、运动许可、确认、依赖和资源调度，然后执行领域服务/后端。
6. Kernel 校验结果契约，保存操作状态；任务结束时关闭仍未完成的调用并保存结果。
7. 客户端把执行报告交给 LLM，生成自然语言回复。总结失败不会重试硬件。

客户端使用 JSON object 约束并不意味着模型一定正确；还要校验外层格式和脚本。AST 校验器属于 `agentic/execution/policy.py`，不是 ROS 或模型内部机制。

## 三种不同的“规划”

| 入口 | 实际发生什么 | 是否运动 |
| --- | --- | --- |
| CLI `--plan-only` | 生成、校验、保存完整任务脚本，不运行其中 SDK/App | 否；也不验证硬件 |
| `pick_block(mode="plan")` | 运行 App，拍照、采集点云、定位并预检查两个机械臂目标 | 不运动，但真实后端读取传感器 |
| `sdk.robot.plan_arm_move` / `plan_relative_move` | 根据反馈和运动学建立短时单次计划 | 不发送运动命令 |

## 脚本语法

入口只有 `async def main(sdk, apps)` 并显式返回。允许局部赋值、列表/字典、元组/列表解包、索引、局部容器元素赋值、if、比较、布尔表达式、加减和 `len`。SDK 结果通过声明的属性读取，App 字典通过索引读取。

禁止导入、循环、额外函数、try、私有属性、属性赋值、任意文件/进程/网络及动态执行；不能覆盖 `sdk`、`apps`、`len`、`main`。SDK/App 调用都要 await，直接传入 `sdk.submit` 的领域 Call 除外。

## 记录与身份

规划草稿与实际执行任务可能使用不同 ID，不要把草稿 ID、任务 ID、App plan_id 和 SDK arm plan_id 混用。各类文件及模型收到的记录见[执行记录](../reference/records.md)。

## 变量检查

校验器在任何 SDK 调用前检查变量是否在所有可到达路径上已赋值。Python 使用 True、False、None；小写 true、false、null 会作为未定义名称拒绝，并报告源码行列。运行时脚本异常也记录异常类型与脚本行号，不把已完成的 SDK 调用误当成未执行。

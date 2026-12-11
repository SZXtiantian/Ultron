# 父子 ACB 运行边界
Daemon 的管理 RPC 负责原始目标与幂等身份。父 ACB 的逻辑 agent_id 稳定，每次取得租约有新的 owner、attempt_id 和 epoch。SQLite 事务持久化规划、派发意图、Kernel 回执、业务验收和恢复决策。外部动作与 SQLite 不共享事务，派发意图采用固定的 Kernel request_id，恢复时先查持久化回执。

每个 Policy revision 对应一个 Sub-ACB。Worker 执行完整 Python，App 内恢复不改变 revision，能力 DAG 用于依赖和追踪。操作的队列、占用、批准和硬件停止仍由现有 Kernel 处理。父级仅接纳可信 App 验证和独立观测，未知效果等待人工。暂停在完整 Policy 边界生效，取消请求传播到仍在执行的 Kernel Task，完成清理后才结束父任务。

事件游标与记录版本独立。历史包含源代码、能力 DAG、子执行报告、证据及决策，可导出后供独立审核。候选接口没有安装或发布权限。

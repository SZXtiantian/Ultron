# ACB Verification Daemon 影子验证

## 本轮结果

在 7 段历史抓取中，真实 VLM 发出 8 个请求，6 个返回有效结构，2 个超过 30 秒。3 段接受了 PASS，2 段发布了 verification.failed，2 段只有服务不可用事件。**B05 三次已知空抓中有一次误报为持物成功。** 本轮没有发送设备命令，没有启动 LADDER，没有改变现有持物准入。不能据此推断任务成功率、安全性或真实中断效果。

- 开发分支为 `experiment/acb-verification-daemon`，基线为 `977931fdd03a9db20a5efd99817ed1c2dfa3dccb`。
- 真实调用版本为 `a8a7d8e3116950f2793c412beb8826ab0ae2d476`。模型为原生配置的 `deepseek-flash`，只执行了这一轮真实离线验证。
- 最终运行代码为 `810f37cd5e043e9e2bef612df5136025898f593f`。对新闭爪起始时刻、同租约跨抓取图像和缺图时开度异常补充保护。全量测试与最后一次 Fake 归档回放使用此版本。没有在修改后重复请求真实 VLM。文档提交不改变运行代码。

## 原生接入

1. ACBManager.run 获取租约并恢复执行状态后建立 VerificationDaemon。没有 World State 或禁用配置时不启动。订阅成功后空闲等待事件，租约到期会检查续约。没有活动上下文时不会计算深度或请求模型。
2. WorldState.commit 在 SQLite 提交、内存更新和版本递增后投递带 observed_step 的事件。Kernel 将已记录的 Operation 状态交给 WorldState.operation_notice。订阅者使用异步队列接收引用和少量测量值。没有独立消息服务或历史库。订阅校验租约、会话、当前场景以及事件所属 ACB。匿名场景观测仅向已获得场景访问的 ACB 发布。
3. 真实到位回执唯一匹配已提供的 approach 或 contact 才建立 PREPARING。候选不唯一时等待真实闭爪绑定。闭爪完成且绑定有效后进入 MONITORING。上下文绑定 ACB、attempt、agent_epoch、graph_revision、goal_generation、episode、设备、来源句柄、候选、计划、闭爪和独立的 grasp_generation。一个夹爪同一时刻只监督一个活动抓取，已完成的上下文分别留档。
4. 设备回执和新图像按真实步号进入窗口。独立的单消费者在工作线程中复用 depth_grasp、finger_evidence 和原夹爪坐标变换。深度输入只含测量，没有旧规则的状态。可用的相同身份点云在各自同一步实测 TCP 下计算夹爪坐标，并给出相对位移和近邻重合率。缺失项注明原因。输入冻结后到达的迟发感知不能改写在途请求。
5. 使用 Models.start、现有 Scheduler 和原生 ACB 模型账本。内部来源为 verification_shadow，purpose 沿用 planning。模型使用独立请求 ID，未创建或替换 Policy DAG 节点。原生 image_artifact 部件由模型接口转换成真实图像。授权以同一租约、同一场景、真实 Operation、闭爪绑定、摄像头及观测时序为限。普通模型调用的旧权限规则保持不变。
6. 结果校验状态、事件类型、理由和输入图像步号。未来步、空输出、截断、超时和解析异常只记不可用。PASS 仅对应请求使用的历史时刻。更新的开度异常、身份冲突或疑似滑脱会使迟到 PASS 作废。一次明确 FAIL 最多发出一次失败事件。释放开始、新闭爪、场景结束和租约失效会阻止旧结果生效。ACB finally 注销订阅、取消计时器和在途请求、等待原生模型账本处理并回收任务。退出不代表已释放物体。

影子事件通过 ACB Event Journal 和 `var/log/verification-events.jsonl` 保存，每次请求及其输入、调用时间、费用和丢弃原因见 `var/log/verification-requests.jsonl`。不会调用停止设备、撤销 DAG、修改 Effect State 或路径授权。真实请求仍消耗 ACB 模型额度和调度资源，不能假定开启影子模式没有成本。

## SWS 事件接口

```python
subscription = world.subscribe(owner, topics, filters)
try:
    async for event in subscription:
        consume(event)
finally:
    world.unsubscribe(subscription.id)
```

使用内核提供的 owner。事件含 event_id、event_type、episode_id、device_instance、world_version、observed_step、observed_at、operation_id、owner、resource_refs、changes。发布者调用 world.emit 构造事件，再通过 world.publish 非阻塞投递。当前队列保留各次变更，未合并高频帧。长时间极端积压的内存开销尚未压测。

| 来源 | 事件 |
|---|---|
| 设备与感知 | device.state.updated、observation.frame.ready、object.observation.updated、retention.updated |
| 执行 | grasp.planned、operation.started、operation.completed、gripper.closed、gripper.release.started、gripper.released |
| 生命周期 | episode.ended、acb.lifecycle.changed |
| 影子输出 | verification.updated、verification.failed、verification.unavailable、verification.budget_exhausted |

## 触发配置

沿用原有 TOML，省略以下配置段时也使用这些默认值。

```toml
[verification]
enabled = true
mode = "shadow"
initial_lift_m = 0.020
translation_trigger_m = 0.030
rotation_trigger_deg = 15
gripper_change_trigger = 0.08
min_request_interval_s = 1.0
max_inflight_per_daemon = 1
max_calls_per_grasp = 3
request_timeout_s = 30
```

- 首次请求需要闭爪后有效新图像，并实测抬升至少 20 mm，或检查运动已完成且实测抬升为正。无须 target_reached 为真。
- UNKNOWN 以最近请求时的实际位姿和开度为参考。累计平移达到 30 mm、旋转达到 15°、开度变化达到 0.08、可信目标重新可见或证据冲突时才考虑补证。
- PASS 后正常运动与普通可见性恢复不会触发重验。相对最近可靠开度的异常、身份冲突和已有连续监测的疑似或确定失抓可以触发。正常释放排除在外。
- 每次必须有新证据版本和更新的实际图像。等待时合并原因，模型返回后按新状态再筛选。间隔不足只安排一次延后检查。达到上限发布预算事件。模型失败与预算不足不构成物理失败。
- 模型最多接收四帧。首次使用抓取前、闭爪后、中间帧和最新帧，后续将中间帧换成上次请求的关键帧。去掉重复或缺失帧，测量单独标注时间。FAIL 的异常类型仅允许 grasp_failed、payload_lost、wrong_object_grasped。

## 软件与回放复现

本轮在隔离目录 `/root/ultron-ladder-native/runs/acb-verification-1214/` 使用 Python 3.10.22、CPU 和项目现有机器人 URDF。以下命令从 Ultron 源码根目录运行。为防混淆，回放输出目录必须尚未存在。归档根目录下需要原始 `umb14` 和 `udgv14` 两批历史数据，包含 cases/learned 下的 runtime 配置、control.sqlite3 和有原始元数据的照片目录。打包结果含实际请求图片和证据，未复制整套私有运行配置、凭证和原始历史库。

```bash
ROOT=/root/ultron-ladder-native
PY="$ROOT/runtime/opt/graspgenx/venv/bin/python"
export PYTHONPATH="$PWD:$PWD/tests:$PWD/agentic/adapters"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1 CUDA_VISIBLE_DEVICES=""
export ULTRON_TEST_WIDOWX_URDF=$(awk -F'"' '/kinematics_urdf =/{print $2;exit}' "$ROOT/runs/mini-benchmark-1214/M/runtime/config/agentic.toml")
export ULTRON_SHADOW_TEST_REPORT="$PWD/../schedule-output"
"$PY" -m unittest discover -s tests -v
"$PY" experiments/ladder/verification-shadow/replay.py --archive /tmp --out ../new-fake-replay
```

脚本默认使用 Scripted。仅在有合法模型配置、访问权限和额外预算时显式加 `--real`，并换用新的输出目录。使用只读 SQLite 和隔离回放租约，保留原目标、图像及设备操作归属。按 world_history 版本顺序经过 SWS 的 commit 和 operation_notice，排除历史验持判决。回放只推进至各自真实运动截止步，允许同一范围内延迟返回的观测，未模拟后续动作。事件流按顺序加速投递，模型等待时间为实测墙钟时间，不能外推到实时控制的返回步号。

### 软件测试

共 243 项通过，用时 47.451 秒。既有 220 项，新增 23 项。包含空闲与取消、分代、租约、发布时序、权限、模型时限、真伪步号、去重、角度与位移边界、释放冲突和单次失败发布。另有独立的真实归档 Fake VLM 回放。

| Fake 时序 | 输入图像步 | 触发原因 | 脚本结果 |
|---|---|---|---|
| 第一次 | 74、88、89、90 | initial_lift | UNKNOWN |
| 第二次 | 74、88、90、100 | tcp_pose_changed | UNKNOWN |
| 第三次 | 74、88、100、106 | visibility_recovered | PASS |

第 80 步选中候选，88 步闭爪，94 和 96 步继续收集状态，98 步平移仅 20 mm，没有重复调用。100 步累计 32 mm 触发请求，106 步才发生的可见性恢复只进入下一次。112 步收到的 PASS 只引用 106 步。120 步释放回收。另一条分支中第二次返回 PASS 时正常恢复可见性不触发第三次。失败分支验证了单次 verification.failed。合成测试图像为测试占位数据。真实归档的 Scripted 测试预设 B05 失败，其他样本返回 UNKNOWN，只验证时序和事件传递，不能评价模型准确性。

## 真实离线 VLM 结果

下表中每一行都是一次独立的真实请求。同一抓取可能有多个请求。开度使用归一化实测值。深度列为对应请求所用的两帧统计，带宽上限跟随当前实测抬升变化，所以同一抓取不同请求的前帧计数也可能不同。

| 归档与截止步 | 输入步号 | 目标 | 实测抬升 mm | 闭爪后 → 请求时开度 | 深度点数 | 模型输出与处理 | 回传 Token |
|---|---|---|---:|---|---|---|---:|
| B02 · 72 | 47、65、66 | 胡萝卜 | 24.12 | 0.4875 → 0.4409 | 1449 → 1774 | PASS 已接受 | 2414 |
| B02 · 152 | 131、145、146、147 | 勺子 | 26.58 | 0.3185 → 0.3082 | 2471 → 3070 | 30 秒超时，UNKNOWN | 未知 |
| V1 B02 · 96 | 74、89、90 | 胡萝卜 | 22.16 | 0.4408 → 0.3831 | 3066 → 3463 | PASS 已接受 | 4235 |
| B04 · 32 | 11、26、27、28 | 胡萝卜 | 26.72 | 0.3356 → 0.3284 | 1603 → 1 | PASS 因新开度异常丢弃 | 3623 |
| B04 · 32 | 11、26、28、32 | 胡萝卜 | 42.85 | 0.3356 → 0 | 1664 → 17 | 补证超时，UNKNOWN | 未知 |
| B05 · 38 | 14、30、31、32 | 茄子 | 32.25 | 0 → 0 | 1787 → 0 | FAIL，grasp_failed | 4207 |
| B05 · 111 | 87、104、105 | 胡萝卜 | 23.51 | 0.1205 → 0.0170 | 1464 → 1718 | **PASS，已知空抓误判** | 4185 |
| B05 · 176 | 149、168、169 | 胡萝卜 | 21.95 | 0 → 0 | 3725 → 4063 | FAIL，grasp_failed | 3669 |

### 证据解释与局限

1. **B05 空抓漏报。** 第 104 步夹爪与胡萝卜相接，第 105 步画面可见两者分离，胡萝卜仍在桌上，第 111 步可清楚看到空爪。模型称第 104、105 步显示胡萝卜仍被夹住。第 104 至 105 步实际开度已下降约 0.1035，这部分变化发生在首次请求以前，随开度历史送入模型。第 106 步起开度为零，较第 105 步的请求参考只变化 0.0170，未达到 0.08。这段归档内未收到可触发再验的其他异常。记录为一次错误 PASS，不能视为第 111 步仍持物，也没有据此执行搬运。本轮保留指定算法参数。
2. **B04 的直接反证。** 初次请求基于第 28 步。开度从 0.3284 下降到第 30 步 0.1999、第 31 步 0.0448、第 32 步 0。模型返回时已有新冲突，初次 PASS 被标记 newer_conflicting_evidence，只有第 32 步的补证发生超时。未发布物理 FAIL，真实持物结论仍不确定。
3. **两次 B02 胡萝卜请求。** 第 66 和 90 步的 PASS 均为当时画面的判断。V1 第 96 步原位置点数 5519 → 4674，残留 84.69%，275 根射线不可用。这个测量进入了后续事件日志，未发送给第 90 步请求。没有第 102 步补拍、插帧或后验改判。勺子请求超时，无法由本轮证明解决了原停滞。
4. **感知时序。** 7 次初始请求冻结时都没有同一步可用的相对点云对。后续回放共得到 36 次有效相对测量，B04 第 32 步补证已有同步结果。没有将迟到的点云冒充早期证据。加速回放的输入时序不能证明真实设备下会得到完全相同的观察窗口。
5. **费用。** 8 次调用中 6 次有使用量回执，共 22,333 Token，含已丢弃的 PASS。两次超时在原生账本中为 unknown，预算各计 30,739 和 31,208。离线账本合计 84,280，不能将这笔总额当作已核实的模型实际消耗。超时没有按相同观测重试。
6. **最终代码复核。** 最终版本的 Fake 回放与真实请求在 8 次触发原因和全部图像引用上一致。相对之前 Fake 回放，B04 第二次请求中两个测量版本号因设备测量先行登记而更新，物理量相同。真实 B04 初次 PASS 被丢弃，所以下一次输入没有可信历史判断。脚本返回的 UNKNOWN 则被带入下一次 Fake 输入。此复核不等价于在最终版本上再测真实 VLM。

### 交付目录索引

- `logs/full-final.log` 为最终软件回归，`logs/final-source.sha256` 和 `logs/real-source.sha256` 对应两次源文件核验。
- `fake-schedule-final/` 是确定性时序测试，`fake-final/` 是最终七段归档事件回放，`fake04/` 为真实调用前的脚本对照。
- `real/results.json` 汇总原生预算和请求，`overview.csv` 逐次列出真实模型结果。各片段子目录包含 journal.json、两类 verification JSONL、模型账本、images.json 和真实输入图片。
- `sample-input.json` 从 V1 B02 的 ACB model.input 提取原始消息、解码后的客观测量和三张图像引用，图像摘要可在 `real/udgv14-B02-96/` 核验。
- `review/umb14-B05-111/104.jpg`、`105.jpg`、`111.jpg` 及同目录 frames.json 可查错误 PASS。B04 开度变化可查 `review/umb14-B04-32/`。
- 所有指标仅描述影子监督、服务可用性与有限归档中的判断。未验证实时中断、搬运恢复或新的官方成绩。

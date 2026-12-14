# UNKNOWN 后的搬运准入

分支 `experiment/unknown-checked-transport` 继承本地最新提交 `6e31e69bef33665ee75cd32002b877b2e7dc24b7`。保留共享上下文和每个 ACB 的 200 万 Token 默认预算。修改前已核对上轮运行源码归档 `Ultron-shadow-source.zip` 和提交 `810f37c`。三个 Kernel 文件与归档逐字节相同，规划提示所在文件已含后续共享上下文修改。本轮未能在线核实远端当前进程实际加载的版本，未部署或干预运行中的实验。

## 执行边界

- `world_state.py` 复用同一场景、ACB、闭爪操作、接触回执、候选及 SWS 资源绑定。闭爪后出现实测向上位移时，允许检查当前抓取的搬运路径。UNKNOWN 持续保留，首次 PASS 才建立验持参考点云。无参考点云时不生成虚假匹配率。
- `effects.py` 对搬运逐段检查最新实测状态、完整路径和下一路点。只允许计划内到达释放位后的显式全张爪。等待感知流同步的原逻辑仍保留。SWS 在收到当前抓取已接受的 Daemon 失败事件或有效同步 FAIL 后阻断下一条搬运命令。没有增加运行中物理中断。复位、重新观测和更换候选沿用现有接口，无自动张爪。可能夹住其他物体时继续阻止释放。
- `discovery.py` 和 `planning.py` 只同步搬运提示，去掉 UNKNOWN 一律等待的指令。未精确到位时原路径不能强行续走，Policy 必须通过现有 `placement.plan` 从实测位置生成合格的剩余路径。Kernel 校验新路径绑定后才可继续。未改动 Daemon 模型判定、抓取算法、控制器、IK、碰撞检查、TaskGraph 或 LADDER。

## 历史准入回放

逐次使用 Mini-Benchmark 的原始 `trace.json`、`world-history.jsonl`、已提交资源和闭爪绑定，按已记录的时间顺序恢复到对应检查点。若当时的感知处理滞后，只等待同一控制步的历史感知结果。通过真实的 EffectState 和 WorldState 代码测试下一条路点请求。表中的 release 是到达释放位置的运动，张爪是单独的命令。脚本没有执行这些路点。原始证据的 SHA-256、完整 ID、实测位置误差、目标路点和原始对应请求见各 JSON。

| 样本 | 步 | 验证操作 | 原始验持 | 测试路点 | 准入 |
|---|---:|---|---|---|---|
| B02 | 72 | 657803cf | PASS | clearance | 允许 |
| B02 | 152 | cc51df92 | UNKNOWN | clearance | 允许 |
| B04 | 32 | 333efd29 | UNKNOWN | transit | 拒绝旧路径，要求从实测位姿重新检查 |
| B05 | 38 | 4b10155d | UNKNOWN | transit | 允许 |
| B05 | 54 | de5bd700 | FAIL | release | 阻断，重复请求仍拒绝 |
| B05 | 111 | 09245e20 | UNKNOWN | transit | 允许 |
| B05 | 126 | 03777928 | FAIL | release | 阻断，重复请求仍拒绝 |
| B05 | 176 | b3103f65 | FAIL | transit | 阻断，重复请求仍拒绝 |
| B05 | 232 | f3c5d885 | UNKNOWN | transit | 允许，后续无明确结论 |

**B02** 第 152 步实测抬升 31.88 mm，到位误差 0.209 mm。视觉回复截断，原请求 `f8536fec30ec4b8b99c06df8c01ff3e9` 被 `precondition_unknown` 拒绝。回放中同一路点获得许可，验持仍为 UNKNOWN。没有后续真实执行数据可以证明勺子最终完成放置。

**B04** 第 32 步抬升 42.85 mm，位置误差 6.573 mm，超过原 5 mm 容差。未曾获得 PASS，剩余规划的持物准入已通过。历史同帧目标与盘子实例分别为 `38ff093389f14ecc9da540a482c4e625` 和 `ad243802f37445f28ab9df841509f0ce`。继续读取原始抓取资源时缺少 `var/data/photos/7067727b87e04b25a71a0c8bff537658/instance-e1219fda698948bdb30d0d8a20d17008/instance.json`。本地归档未包含可验证的完整 Mask、点云和深度资源。原始资源完整性检查仍生效，未证明真实剩余路径可行。软件测试另用合成回执验证合格的剩余路径可被绑定，拒绝不合格的规划结果。

**B05** 三次明确失败均被拒绝。第 38、111 步尚未获得明确失败，回放允许进入下一段，原始账本也记录了这两段实际运动。第 54、126 步才确认失败。这说明按新语义，确认前可能发生空载搬运。未用后来的证据提前判定，也没有把单独的影子模型回放结果混入当时的正式执行历史。

## 软件验证与复现

WSL Ubuntu 22.04、Python 3.10、CPU。原有 256 项及新增 11 项共 267 项最终全部通过，耗时 48.488 秒。早期整套测试和单项复查中，模拟进程崩溃恢复用例曾在预期 WAITING_HUMAN 时读到 QUEUED。基线对照、当前代码诊断和最终全量回归均通过。保留早期失败日志，未改动恢复实现，间歇性原因尚未确定。

在安装原项目测试依赖并备好 WidowX URDF 和网格的仓库根目录运行以下命令。

```bash
export CUDA_VISIBLE_DEVICES="" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
export ULTRON_TEST_WIDOWX_URDF=/path/to/wx250s.urdf
export PYTHONPATH="$PWD:$PWD/tests:$PWD/agentic/adapters"
python -m unittest discover -s tests -v
python experiments/ladder/unknown-transport/replay.py /path/to/Mini-Benchmark-1214/results /path/to/replay-output
```

未调用真实模型，未启动新仿真。回放结果不计作新增抓放次数或官方成功率。

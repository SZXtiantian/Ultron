# LADDER 原生 SDK 执行与验收

在 LADDER 部署的 `config/agentic.toml` 配置本机兼容 Chat Completions 的视觉服务。

```toml
[vision]
enabled = true
base_url = "http://127.0.0.1:43265/v1"
model = "Qwen3-VL-8B-Instruct"
```

使用 `deploy/ladder_vision.py` 的 LADDER 启动器还支持 `server_executable` 和 `weights` 两个绝对路径。配置这两项后，启动器在设备会话开始时等待模型就绪，在会话结束时回收自己启动的进程。

设备就绪后，可以用 `runtime/bin/agentic ask --mode task '…'` 发送自然语言任务。父 ACB 通过 Kernel 调度相机、位姿和夹爪读取。视觉服务读取本轮 JPEG，为可见物体提供像素；当前帧的 `pixel_to_base` 返回基座坐标。规划器接收这些观测，自行生成 SDK 操作。经验记录的 `planning_scene` 保留图像、深度查询任务 ID、定位点及动作前位姿。

原生策略结束后，父 ACB 独立采集新观测。定量位移由前后基座位姿计算，容差取 2 毫米和要求位移的 10% 中较小者。拍照要求引用执行任务中的相机操作。视觉关系由视觉模型根据最终帧判读；看不清的条件保留为未知。执行任务的 `status` 描述代码运行结果，`outcome` 描述目标验收，`native_verification` 保存独立观测。

正式评估可在创建 ACB 时预先指定每个验收条件的检查项。以下示例固定照片和位移的标准。普通自然语言入口会在执行前生成并记录检查项。

```python
parent = await client.acb_create(
    "拍一张照片，并将末端沿基座 Z 轴上移 2 厘米。",
    acceptance_criteria=["拍照并上移 2 厘米"],
    sdk_checks=[[{"kind": "photo"}, {"kind": "translation", "delta_m": [0, 0, 0.02]}]],
)
```

LADDER 的基准得分读取该回合的原始 `results.yaml` 和 `episode_meta.yaml`。父 ACB 的判读保存在执行记录中。比较多个回合时应保留全部回合、布局、设备状态及原始录像。

在已绑定设备的远程部署根目录运行单回合评估：

```sh
/opt/conda/bin/python src/Ultron/deploy/evaluate_ladder.py --task all2_plate --layout 3
```

运行器创建独立会话，从设备读取本回合指令，用原生 CLI 执行一次，并等待官方录像和评分写完。每次运行都会打印独立输出目录。`evaluation.json` 中的 `agent` 记录父 ACB 结果，`benchmark` 指向官方评分、元数据和录像。运行器的退出码说明资料是否收集完整，任务成败以对应评分字段为准。

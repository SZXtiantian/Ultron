# 测试 App

## 配置与模拟测试

在仓库根目录执行：

```bash
python -m unittest discover -s tests -v
python deploy/generate_sdk.py --check
npm ci --ignore-scripts --prefix client
npm test --prefix client
```

当前 Python 测试覆盖 App 配置合并、字段类型/范围、未知键、Manifest、模型清单隔离、无执行的配置查询，以及模拟后端抓取规划。客户端测试覆盖上下文、规划输出和交互逻辑；不是硬件验收。

## 分阶段验证

| 阶段 | 验证内容 | 不证明什么 |
| --- | --- | --- |
| 静态/配置 | 清单、Schema、脚本语法、生成 SDK 是否一致 | 不证明设备可用 |
| mock | SDK 调用、调度、业务组合和结果结构 | 不证明实机几何或反馈 |
| 真实只读 | 节点、相机、点云、关节、模型和标定 | 不证明运动路径安全 |
| 真实运动 | 在明确许可和清空范围后逐步验收 | 不能由模拟通过替代 |

使用独立根目录做测试，保持默认 mock 和禁止运动。App 规划测试必须检查没有提交运动能力。CLI `--plan-only` 不运行 App，不能代替 App 的模拟测试。

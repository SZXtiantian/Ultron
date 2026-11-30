# 如何贡献

先确认修改所属层：SDK 契约、Kernel 调度、领域服务、适配器、App 或客户端。机器人厂商依赖应放在适配器，抓取业务应放在 App，接口知识写进对应 Skill。

## 检查

```bash
python deploy/generate_sdk.py --check
python -m unittest discover -s tests -v
npm ci --ignore-scripts --prefix client
npm test --prefix client
```

修改 `agentic/sdk/contracts.py` 后运行 `python deploy/generate_sdk.py` 更新客户端/类型。同步接口文档、相关 Skill 和必要测试；不要直接修改生成文件而遗漏契约。

提交时说明行为、验证范围和未验证部分。不要把模拟测试写成实机验收；涉及真实动作需操作者明确许可。不要提交密钥、模型、数据集、虚拟环境、node_modules、日志、运行目录或个人清理记录。

GitBook 中文导航位于 `gitbook/SUMMARY.md`，英文入口位于 `gitbook/en/README.md`。API 页面采用说明、Parameters、Returns、Example 格式。仓库使用 Apache License 2.0，见根目录 LICENSE。

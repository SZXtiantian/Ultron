# SDK Skill 与 App Skill

Skill 是给模型的知识文档，入口为 `SKILL.md`。Skill 不执行代码，不调用/嵌套另一个 Skill；当前加载器只读取平铺的一层目录。

```text
skills/
├── sdk/
│   ├── core/SKILL.md
│   ├── robot/SKILL.md
│   ├── system/SKILL.md
│   └── llm/SKILL.md
└── app/
    ├── inspect_station/SKILL.md
    └── pick_block/SKILL.md
```

## 如何传给 LLM

客户端每轮读取能力目录、App 元数据和两类 Skill 全文，拼入本轮模型提示，而不是只提供文件路径或让模型自行浏览。对话模式也读取这些资料，回答接口问题；任务模式结合当前 Kernel 目录生成脚本。

| 信息 | 作用 |
| --- | --- |
| Capabilities | 机器契约：sdk_method、input/output_schema、效果、资源、期限、错误等 |
| App 元数据 | 已安装可执行 App 的身份、用途和任务参数 |
| SDK Skill | 单位、坐标、调用规则、结果语义及接口组合说明 |
| App Skill | 业务能力、参数、模式、结果与使用限制 |

当前不做按需检索或多层 Skill 选择。单个 Skill 最多 64 KiB，全部内容另有总字符预算；不要把大模型权重、日志或数据集放进去。模型知道照片路径不等于看到了照片，`llm.chat` 也不会自动读取图像或整个工程。

## 写法

通用规则放在 core，具体任务示例放在对应 SDK 方法条目或 App Skill。描述“能做什么”时同时注明单位、必要输入、是否动作和未验证部分。不要在通用段落硬编码“某任务一定走 SDK/App”，也不要把业务参数混进内核接口。

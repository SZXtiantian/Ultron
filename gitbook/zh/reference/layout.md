# 仓库与部署目录

## 源码仓库

```text
Agentic_OS/
├── agentic/          Python SDK、Kernel、适配器、执行层与 CLI
├── client/           TypeScript 对话客户端与 TUI
├── apps/             内置可执行 App
├── skills/           SDK Skill / App Skill
├── config/           可公开配置示例
├── deploy/           安装、客户端构建和 SDK 代码生成
├── tests/            App 配置与模拟流程回归测试
├── gitbook/          中英文文档与资源
├── pyproject.toml    Python 包元数据、依赖、入口和打包资源
├── MANIFEST.in       源码分发包含的资源规则
└── README.md         项目入口
```

## 单目录部署

```text
agentic_os/
├── bin/              绑定当前根目录的启动器
├── .venv/            Python 包及依赖
├── runtime/node/     固定版本 Node
├── client/           构建后的终端客户端与运行依赖
├── apps/             可执行 App 与 app.toml
├── skills/           模型参考知识
├── config/
│   ├── agentic.toml
│   ├── secrets.env   可选密钥文件
│   └── apps/         可选 App 参数覆盖
└── var/              任务、上下文、产物、日志、endpoint 和安装记录
```

安装器创建运行布局；构建缓存和 npm/node_modules 等属于构建/运行依赖，不提交源码。`var/install.json` 由安装器生成；运行器不把它当作 SDK、App 或 ROS 配置。卸载整个部署前应另行处理需要保存的 var 数据。

# 安装

## Requirements

- Python 3.10 或更新版本；真实 ROS 后端要求 Linux。
- 安装时可访问 Python/npm 软件源和 `nodejs.org`。
- 一个空的安装目录；安装器不覆盖已有部署。

在源码仓库根目录执行：

```bash
python deploy/install.py --root "$HOME/agentic_os"
"$HOME/agentic_os/bin/agentic" call system.info
```

安装器创建虚拟环境、安装 Python 包，下载并校验固定版本 Node 24.16.0，然后构建 TypeScript 客户端。运行时不依赖用户另外安装的 Node。Windows 同样支持安装，入口为 `bin/agentic.cmd`；Windows 不支持真实 ROS 后端。

## 安装结果

所有程序、配置和数据归入一个安装根目录，见[目录结构](../reference/layout.md)。默认后端为 `mock`，不需要 ROS 或真实硬件。模型调用需要另行填写[配置](environment-variables.md)。

安装器不修改 PATH、shell 初始化文件或 systemd，不自动启动厂商 ROS 服务。示例中的 `agentic` 均指安装目录的入口；未加入 PATH 时使用完整路径：

```bash
export PATH="$HOME/agentic_os/bin:$PATH"
agentic
```

如需持久加入 PATH，由用户将这条 PATH 设置写入自己的 shell 配置。无需手动激活 `.venv`。

## 其他安装参数

```bash
python deploy/install.py --help
```

`--wheel` 指定预构建的 Python wheel，`--node-archive` 指定已下载的官方 Node 压缩包，后者仍校验校验和。完整客户端安装仍需要 npm 依赖。当前安装器只用于新安装，不提供原地升级或包管理器分发命令。

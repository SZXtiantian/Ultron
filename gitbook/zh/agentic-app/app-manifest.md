# App Manifest 与配置

## Manifest

`apps/<app_id>/app.toml` 集中描述应用身份、任务参数、默认配置及校验规则：

```toml
id = "example_app"
description = "Describe the executable behavior and limits."
parameters = ["target"]
optional_parameters = ["mode"]

[config]
arm_duration_s = 3.0

[config_schema.arm_duration_s]
type = "number"
minimum = 1.0
maximum = 10.0
```

| 字段 | 必需 | 说明 |
| --- | --- | --- |
| `id` | 是 | 与平铺 App 目录名相同 |
| `description` | 是 | 应用用途与限制 |
| `parameters` | 是 | 必填任务参数名列表，可为空 |
| `optional_parameters` | 否 | 可选任务参数名列表 |
| `config` | 否 | 持久参数默认值 |
| `config_schema` | 有 config 时需要 | 每个配置字段的类型与范围，键必须和 config 完全一致 |

当前校验规则支持 `number`、`integer`、`string`、`boolean` 标量，以及对应的 `minimum/maximum`、`minLength/maxLength`、`enum`、`description`。不支持嵌套配置和数组设置。布尔值不能冒充数值，NaN/Infinity 会拒绝。

## 用户覆盖

可选文件 `config/apps/<app_id>.toml` 只写需要改变的字段：

```toml
arm_duration_s = 4.0
```

加载顺序为 App `[config]` → 用户顶层字段覆盖 → 合并后校验。默认值错误属于 `app_manifest`；用户未知项、错误类型、超范围或 TOML 语法错误属于 `app_configuration`。校验发生在 App 导入和 SDK 调用之前，跨字段业务约束由 App 继续检查。

全部采用默认值时不需要用户文件。旧 `defaults.toml` 已移除。任务参数不参与这层配置合并，环境变量也不会逐字段覆盖 App 设置。

## 查询与模型可见性

```bash
agentic app-config pick_block
agentic app-config pick_block --json
```

返回有效 `values`、逐字段 `sources`（app/user）、默认和覆盖路径、覆盖文件是否存在。查询不启动 Kernel、不导入 App。

模型 App 清单只包含 `id`、`description`、`parameters` 和可选参数列表，不包含默认配置或配置 Schema。配置由用户和开发者管理，不让模型把持久设置误当成本轮任务参数。

## 阶段资源租约

受信任 App 可声明 [resource_scopes]，字段值为 robot.* 或 mock.* 资源列表。App 使用 async with context.scope(sdk, "execution") 包住需要状态一致性的阶段；租约按 FIFO/fair 准入，取消由 Kernel 清理。当前不支持嵌套 scope，scope 内不能在尚有活动 SDK 操作时自行释放。pick_block 声明 arm/gripper/camera/base 阶段租约，防止其他任务插入其动作阶段。

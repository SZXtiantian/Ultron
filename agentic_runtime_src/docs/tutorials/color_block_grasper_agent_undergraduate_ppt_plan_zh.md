# color_block_grasper_agent 本科生教学 PPT 逐页设计稿

来源教程：

```text
/home/ubuntu/Agentic_OS_ROS_publish/agentic_runtime_src/docs/tutorials/color_block_grasper_agent_undergraduate_zh.md
```

目标听众：零基础本科生，可能不知道 ROS2、Runtime、Agent App、机械臂抓取、视觉检测是什么。

建议课时：90 到 120 分钟。

建议页数：42 页。

设计原则：

```text
每页只讲一个概念。
每页上屏文字控制在 1 到 3 行。
复杂内容放到图里，不堆长段文字。
代码只放关键 3 到 8 行。
所有机器人动作都画出“谁有权控制真实硬件”。
```

图片来源建议：

```text
优先使用自绘图、Mermaid 流程图、Figma/Canva 图形、截图和简单示意图。
如需网络图片，只使用官方 logo、开源许可图标或 CC0/CC-BY 素材，并在 PPT 备注页标注来源。
本设计稿默认不依赖网络图片。
```

## 统一视觉风格

推荐 16:9 深浅结合的工程课件风格：

```text
背景：#F8FAFC 或白色
主色：#2563EB 蓝色，表示 Runtime / Kernel
安全色：#16A34A 绿色，表示验证通过
风险色：#DC2626 红色，表示真实机器人危险动作
硬件色：#F59E0B 橙色，表示 ROS2 bridge / hardware
代码块背景：#0F172A，文字 #E5E7EB
```

图形约定：

| 元素 | 画法 |
| --- | --- |
| User | 人形 icon 或圆形头像 |
| Agent App | 蓝色圆角矩形 |
| Runtime / Kernel | 深蓝色矩形 |
| System Skill | 紫色小卡片 |
| ROS2 Bridge | 橙色矩形 |
| Robot Hardware | 机械臂/相机/夹爪 icon |
| 权限检查 | 盾牌 icon |
| 审计日志 | 文档 icon |
| 失败 | 红色错误卡片 |
| 验证成功 | 绿色勾选卡片 |

## 图片资产清单

这些图建议自己画，后续每页会引用对应 ID。

| 图片 ID | 名称 | 建议画法 |
| --- | --- | --- |
| D01 | 机器人动作会影响真实世界 | 左边代码窗口，右边机械臂和人/桌面，红色风险箭头 |
| D02 | ROS2 五个基础概念 | node/topic/service/action/message 的图标卡片 |
| D03 | Agentic OS 分层架构 | 从 User 到 Robot Hardware 的竖向层级图 |
| D04 | Agentic App 目录树 | 用文件夹树截图式卡片画出 app.yaml/main.py/tests |
| D05 | 开发流程十步 | 横向时间线 |
| D06 | 用户一句话到 JSON plan | 左边中文任务，右边 JSON 卡片 |
| D07 | manifest 权限卡 | app.yaml 像权限申请表，旁边有盾牌 |
| D08 | main.py 入口函数 | `run(ctx, **kwargs)` 代码卡片 |
| D09 | 固定状态机 | 从 LLM plan 到 report 的流程图 |
| D10 | 不允许绕过 Runtime | 左边红色禁止路径直连 ROS2，右边绿色 Runtime 路径 |
| D11 | system skill 调用链 | App -> Runtime -> Skill manifest -> ROS2 Bridge -> Hardware |
| D12 | skill 到 bridge 映射表 | 五张 skill 卡片连到两个 bridge node |
| D13 | RGB/depth/CameraInfo 输入 | 三路相机数据流进入 detect service |
| D14 | LAB 颜色分割 pipeline | 原图 -> resize/blur -> LAB mask -> contour -> detection |
| D15 | ROI 过滤示意 | 图像框上画检测 ROI 和红块候选 |
| D16 | 深度 ROI 和反投影 | 像素点、depth ROI、相机坐标轴 |
| D17 | 视觉对中 | 目标十字、颜色块中心、误差 dx/dy |
| D18 | 对中 pulse 更新 | dx/dy -> gain -> servo1/servo4 pulse |
| D19 | 相机坐标到机械臂坐标 | 三个坐标系和矩阵乘法箭头 |
| D20 | 抓取规划三点 | pregrasp、pick、lift 三个点 |
| D21 | IK service | position + pitch 输入，servo1..5 pulse 输出 |
| D22 | 抓取 pulse 时间线 | open、pregrasp、pick、close、lift、reset |
| D23 | 夹爪 ROI 验证 | post-pick 图像下方 ROI，候选红块，绿色/红色框 |
| D24 | 成功不等于夹住 | motion_completed 与 verified_held 两张对比卡 |
| D25 | 结构化错误卡 | error_code、reason、missing、next_action |
| D26 | memory/storage/audit | 结果写入三个桶：memory、storage、audit |
| D27 | 测试金字塔 | manifest、boundary、failure、smoke |
| D28 | 常见错误禁止牌 | rclpy、/cmd_vel、fake success、API key |
| D29 | 自己开发新 App | 从模板复制到测试通过的路线图 |
| D30 | 最终心智图 | Agentic App = 受权限约束的任务编排器 |

## 可直接使用的 Mermaid 图

### M01 Agentic OS 分层

```mermaid
flowchart TD
  U[User] --> A[Agent App]
  A --> SDK[Agentic SDK]
  SDK --> R[Agentic Runtime / Kernel]
  R --> C[Robot Capability Layer]
  C --> B[AgenticOS ROS2 Bridge]
  B --> ROS[ROS2]
  ROS --> H[Robot Hardware]
```

### M02 system skill 调用链

```mermaid
flowchart LR
  App[Agent App] -->|ctx.kernel.skill.call| Runtime[Runtime]
  Runtime --> Manifest[Skill Manifest]
  Manifest --> Checks[Permission + Locks + Safety + Audit]
  Checks --> Bridge[ROS2 Bridge]
  Bridge --> Robot[Camera / Arm / Gripper]
  Robot --> Bridge
  Bridge --> Runtime
  Runtime --> App
```

### M03 color block 状态机

```mermaid
flowchart TD
  T[User task] --> L[LLM JSON plan]
  L --> V[Validate plan]
  V --> P[Validate policy]
  P --> H[Human confirmation]
  H --> R[Readiness checks]
  R --> A[arm_home]
  A --> C[center color block]
  C --> D[detect color block]
  D --> E[capture evidence]
  E --> Pick[pick color block]
  Pick --> Reset[reset arm_home holding gripper]
  Reset --> Verify[verify held]
  Verify --> Stable[verify again after delay]
  Stable --> Place[place or keep holding]
  Place --> Report[memory + storage + report]
```

### M04 视觉检测 pipeline

```mermaid
flowchart LR
  RGB[RGB Image] --> Resize[Resize 1/2]
  Resize --> Blur[Gaussian Blur]
  Blur --> LAB[BGR to LAB]
  LAB --> Mask[inRange]
  Mask --> Morph[Erode + Dilate]
  Morph --> Contours[Contours]
  Contours --> ROI[ROI + Area Filter]
  ROI --> Detect[Detection JSON]
```

### M05 抓取规划

```mermaid
flowchart LR
  CamPos[camera_position_m] --> TF[Hand-eye transform]
  TF --> Offset[Pick offsets]
  Offset --> Bounds[Workspace bounds]
  Bounds --> IK[IK service]
  IK --> Pulses[pregrasp / pick / lift pulses]
  Pulses --> Motion[Servo motion sequence]
```

## Slide 01 封面

上屏文字：

```text
从第一性原理开发 Agentic App
以 color_block_grasper_agent 为例
```

图片/图示：

```text
使用 D30 的简化版：用户一句话 -> Agentic App -> Runtime -> 机械臂夹红块。
画面中间放红色方块和机械臂，不要放代码。
```

讲者提示：

```text
今天不是教大家写一个普通 ROS2 node，而是教大家怎样在能影响真实机器人的系统里写一个安全、可审计、可验证的 Agentic App。
```

## Slide 02 这节课结束后你要会什么

上屏文字：

```text
1. 看懂 Agentic App 的边界
2. 看懂 color_block_grasper_agent 的完整链路
3. 能仿写一个安全的简单 App
```

图片/图示：

```text
三张横向目标卡片：边界、链路、仿写。
每张卡片一个 icon：盾牌、链条、铅笔。
```

讲者提示：

```text
这三个目标对应“为什么这样设计”“这个例子怎么跑到底层”“你自己怎么写”。
```

## Slide 03 第一性原理：机器人不是网页按钮

上屏文字：

```text
代码会改变物理世界
物理世界需要权限、安全、审计
```

图片/图示：

```text
使用 D01。
左侧代码窗口写 run task，右侧机械臂靠近桌上物块。
中间箭头标注“真实动作”。
```

讲者提示：

```text
网页按钮点错了可以刷新，机械臂动作错了可能碰撞。Agentic App 的设计从这里开始。
```

## Slide 04 这个 App 不是普通 ROS2 程序

上屏文字：

```text
不是 ROS2 node
不是硬件驱动
不是 LLM wrapper
```

图片/图示：

```text
三张红色禁止卡：
rclpy、/cmd_vel、MoveIt/Nav2 direct。
右侧一张绿色卡：Agent App -> Runtime skill。
```

讲者提示：

```text
这页先立边界。App 不能直接碰 ROS2 和硬件，因为那会绕过 Runtime 的权限、安全和审计。
```

## Slide 05 ROS2 是什么

上屏文字：

```text
ROS2 = 机器人程序之间通信的系统
node / topic / service / action / message
```

图片/图示：

```text
使用 D02。
五个卡片围成一圈，中间写 ROS2。
topic 画广播箭头，service 画问答箭头，action 画进度条。
```

讲者提示：

```text
不用深入 DDS，只要让学生知道 ROS2 是很多机器人程序互相传数据的系统。
```

## Slide 06 传统 ROS2 App 的写法

上屏文字：

```text
订阅相机
处理图像
直接调用机械臂
```

图片/图示：

```text
画一个传统链路：
App -> Camera topic
App -> Arm action
App -> Gripper topic
整条链用灰色，旁边放问号：谁检查权限？
```

讲者提示：

```text
传统写法能跑，但在 Agentic OS 中不是我们要的应用层形态。
```

## Slide 07 Agentic OS 分层

上屏文字：

```text
App 表达任务
Runtime 管安全
Bridge 接触 ROS2
```

图片/图示：

```text
使用 D03 或 Mermaid M01。
每层只写一个短词，颜色区分 App、Runtime、Bridge、Hardware。
```

讲者提示：

```text
这是整节课最重要的架构图。后面所有代码都要能放回这张图里。
```

## Slide 08 color_block_grasper_agent 在哪一层

上屏文字：

```text
它是 Agent App
负责任务编排，不负责实时控制
```

图片/图示：

```text
复用 D03，在 Agent App 层高亮 color_block_grasper_agent。
Bridge 和 ROS2 层用淡色显示。
```

讲者提示：

```text
让学生建立定位：我们写的是 App 层，不是 bridge 层。
```

## Slide 09 用户任务长什么样

上屏文字：

```text
“把红色颜色块夹到左边托盘”
```

图片/图示：

```text
左侧对话气泡放用户原话。
右侧画桌面、红块、左托盘、机械臂。
```

讲者提示：

```text
从这一句话开始，逐步拆成 LLM plan、权限、安全、检测、抓取、验证。
```

## Slide 10 先问风险，不先写代码

上屏文字：

```text
会动机械臂
会闭合夹爪
需要人工确认
```

图片/图示：

```text
风险矩阵卡片：
感知 = 低风险
机械臂移动 = 高风险
夹爪闭合 = 高风险
报告 = 低风险
```

讲者提示：

```text
本科生容易从算法开始，这里要训练他们先问风险。
```

## Slide 11 App 目录结构

上屏文字：

```text
app.yaml: 权限申请表
main.py: 任务状态机
tests/: 边界和失败路径
```

图片/图示：

```text
使用 D04。
画目录树，只高亮 app.yaml、main.py、tests、workflows/default.yaml。
```

讲者提示：

```text
不要逐个文件讲太久，先让学生知道每个文件的角色。
```

## Slide 12 开发流程十步

上屏文字：

```text
需求 -> manifest -> main.py -> skill -> 验证 -> 测试
```

图片/图示：

```text
使用 D05。
横向时间线 6 个节点，下面用小字标注“从模板创建”“跑边界检查”。
```

讲者提示：

```text
把复杂开发过程压缩成一条路线。
```

## Slide 13 app.yaml 是权限申请表

上屏文字：

```text
我是谁？
我能做什么？
我需要哪些能力？
```

图片/图示：

```text
使用 D07。
左边画 app.yaml 文件卡片，右边三枚盾牌：
permissions、required_capabilities、safety_policy。
```

讲者提示：

```text
manifest 不是文档装饰，它决定 Runtime 会不会允许 App 调能力。
```

## Slide 14 app.yaml 中最重要的字段

上屏文字：

```yaml
entrypoint: main:run
allow_manipulation: true
max_concurrent_tasks: 1
```

图片/图示：

```text
一张 YAML 代码卡片，旁边画三个注释气泡：
入口、允许机械臂、禁止并发抢资源。
```

讲者提示：

```text
只展示最能说明问题的三行，不要把整个 YAML 塞进 PPT。
```

## Slide 15 main.py 入口

上屏文字：

```python
async def run(ctx: AgentContext, **kwargs):
    ...
```

图片/图示：

```text
使用 D08。
代码卡片旁边画 ctx 是“安全遥控器”。
遥控器按钮写 llm、kernel.skill、memory、report。
```

讲者提示：

```text
ctx 是 Runtime 给 App 的能力入口，App 不应该自己创建 ROS2 client 或 LLM client。
```

## Slide 16 LLM 只做计划

上屏文字：

```text
LLM 输出 JSON plan
不输出舵机 pulse
不直接控制机器人
```

图片/图示：

```text
使用 D06。
左侧用户句子，右侧 JSON 卡片，只显示 target_color、place_target、needs_confirmation。
```

讲者提示：

```text
强调 LLM 不是执行者，只是把自然语言变成受约束计划。
```

## Slide 17 JSON plan 必须被校验

上屏文字：

```text
颜色必须在 allowlist
步骤必须完全固定
风险必须声明清楚
```

图片/图示：

```text
画一个 JSON 卡片进入“Validate”筛子。
通过的是绿色 plan，失败的是 COLOR_BLOCK_LLM_PLAN_INVALID。
```

讲者提示：

```text
LLM 输出不能直接执行。App 用确定性代码逐项检查。
```

## Slide 18 固定状态机

上屏文字：

```text
不是自由发挥
而是固定顺序执行
```

图片/图示：

```text
使用 D09 或 Mermaid M03。
只保留 8 个大节点：
plan、confirm、readiness、center、detect、pick、verify、place/report。
```

讲者提示：

```text
真实机器人不能让 LLM 临时跳过验证或多试几次。
```

## Slide 19 人工确认是安全边界

上屏文字：

```text
真实 manipulation 必须 CONFIRM
没有确认，不执行
```

图片/图示：

```text
画一个弹窗：
Confirm real manipulation?
[CONFIRM] [CANCEL]
后面接绿色/红色分叉。
```

讲者提示：

```text
这个 App 不是自动把任何自然语言都变成动作。真实抓取需要人确认。
```

## Slide 20 App 不能直接碰 ROS2

上屏文字：

```text
禁止直连：
rclpy / topic / Nav2 / MoveIt / servo
```

图片/图示：

```text
使用 D10。
红色路径：App -> ROS2 topic，打叉。
绿色路径：App -> Runtime -> Bridge -> ROS2。
```

讲者提示：

```text
这是架构边界，也对应测试脚本 check_agentic_app_boundaries.py。
```

## Slide 21 system skill 调用链

上屏文字：

```text
skill 不是魔法
它是受控的能力入口
```

图片/图示：

```text
使用 D11 或 Mermaid M02。
App -> Runtime -> Skill Manifest -> Checks -> Bridge -> Hardware。
```

讲者提示：

```text
这页开始打开黑盒。我们仍然遵守 App 边界，但教学上要讲到底层细节。
```

## Slide 22 skill 到 bridge 的映射

上屏文字：

```text
perception.* -> inspection_bridge_node
manipulation.* -> manipulation_bridge_node
```

图片/图示：

```text
使用 D12。
左边五张 skill 卡，右边两个 bridge node。
连线标出 service 或 action。
```

讲者提示：

```text
让学生知道每个 skill 背后到底是哪个 ROS2 bridge 接口。
```

## Slide 23 detect skill 的输入

上屏文字：

```text
RGB: 找颜色
Depth: 算距离
CameraInfo: 像素转 3D
```

图片/图示：

```text
使用 D13。
三条数据流进入 detect_color_block service。
每条流上写 topic 示例。
```

讲者提示：

```text
这是感知的三要素。只有 RGB 没有 depth，不足以规划真实抓取点。
```

## Slide 24 LAB 颜色检测 pipeline

上屏文字：

```text
BGR -> LAB -> mask -> contour -> candidate
```

图片/图示：

```text
使用 D14 或 Mermaid M04。
最好画成 5 张小图串联：
原图、LAB mask、形态学、轮廓、检测圆。
```

讲者提示：

```text
重点解释为什么不是 LLM 看图，而是确定性的 OpenCV pipeline。
```

## Slide 25 ROI 和面积过滤

上屏文字：

```text
只在有效区域找目标
小噪点直接丢弃
```

图片/图示：

```text
使用 D15。
图像框内画检测 ROI：
x <= 0.78W
y >= 0.08H
红色候选圆，灰色背景噪声打叉。
```

讲者提示：

```text
ROI 是工程里的“先验知识”，帮助减少误检。
```

## Slide 26 深度和相机坐标

上屏文字：

```text
Z = depth
X = (u - cx)Z / fx
Y = (v - cy)Z / fy
```

图片/图示：

```text
使用 D16。
左边图像像素点，右边相机坐标系 XYZ。
中间放公式。
```

讲者提示：

```text
这一页给出核心数学。学生只要记住像素加深度和内参才能变成 3D 点。
```

## Slide 27 detect 输出长什么样

上屏文字：

```json
"center_px": [400, 360]
"depth_m": 0.30
"camera_position_m": [0.04, 0.06, 0.30]
```

图片/图示：

```text
一张 detection JSON 卡片。
旁边把 center_px 连到图像点，把 camera_position_m 连到 3D 坐标轴。
```

讲者提示：

```text
App 后面只接受有这些字段的 detection。缺字段就失败。
```

## Slide 28 center skill：先对中再抓

上屏文字：

```text
目标点：(0.52W, 0.78H)
误差：dx, dy
小步调整相机/机械臂姿态
```

图片/图示：

```text
使用 D17。
图像中画目标十字，红块中心，dx/dy 箭头。
```

讲者提示：

```text
对中不是为了好看，而是为了让后续 3D 定位和抓取更稳定。
```

## Slide 29 视觉对中的 pulse 更新

上屏文字：

```text
base_delta = clip(dx * -100, -8, 8)
pitch_delta = clip(-dy * 50, -8, 8)
```

图片/图示：

```text
使用 D18。
左侧 dx/dy，进入 gain 盒子，输出 servo1/servo4 pulse。
底部画 pulse limits: base [440,560], pitch [120,260]。
```

讲者提示：

```text
讲清楚 App 没有算这个，bridge 在安全范围内做低速视觉伺服。
```

## Slide 30 pick skill：抓取前检查

上屏文字：

```text
detection 合法
kinematics 可用
机械臂不忙
workspace 合法
```

图片/图示：

```text
四个检查卡片排成门禁流程。
任一失败通向 COLOR_BLOCK_PICK_FAILED 或 BACKEND_UNAVAILABLE。
```

讲者提示：

```text
这页展示真实动作前的防线。
```

## Slide 31 相机坐标到机械臂坐标

上屏文字：

```text
P_camera -> hand-eye transform -> P_arm
```

图片/图示：

```text
使用 D19。
画相机坐标系、手爪坐标系、机械臂/world 坐标系。
中间写 T_world_hand @ T_hand_camera @ P_camera。
```

讲者提示：

```text
这是从“看见目标”到“机械臂知道去哪”的关键。
```

## Slide 32 抓取点、预抓取点、抬升点

上屏文字：

```text
pregrasp = pick + 0.04m
lift = pick + 0.08m
```

图片/图示：

```text
使用 D20。
在红块上方画三个空间点：
pregrasp、pick、lift。
用不同颜色和竖向箭头表示。
```

讲者提示：

```text
机械臂不是直接撞向物体，而是先到上方，再下探，再抬升。
```

## Slide 33 IK：位置变成舵机 pulse

上屏文字：

```text
输入：position + pitch
输出：servo1..5 pulse
```

图片/图示：

```text
使用 D21。
左边 position/pitch，进入 IK service，右边输出 [p1,p2,p3,p4,p5]。
```

讲者提示：

```text
不要把 pulse 说成角度。当前公开的是舵机 pulse，单位是 pulse。
```

## Slide 34 抓取动作时间线

上屏文字：

```text
open -> pregrasp -> pick -> close -> lift -> reset
```

图片/图示：

```text
使用 D22。
横向时间线，每段一个动作图标：
打开夹爪、移动、下探、闭合、抬升、回 home。
标出 servo10=150 open, servo10=650 close。
```

讲者提示：

```text
这里把真实机器人动作串起来。强调每一步都有 duration 和 settle。
```

## Slide 35 为什么 motion success 不够

上屏文字：

```text
运动完成 != 夹住物体
需要独立视觉验证
```

图片/图示：

```text
使用 D24。
左卡：motion_completed=true，但红块可能还在桌上。
右卡：verified_held=true，红块在夹爪 ROI。
```

讲者提示：

```text
这是整节课很关键的机器人思维：执行动作不是证明结果。
```

## Slide 36 held verification：夹爪 ROI

上屏文字：

```text
只看夹爪区域
不看整张图
```

图片/图示：

```text
使用 D23。
图像下方画 ROI：
x: 0.20 到 0.92
y: 0.72 到 1.0
红块候选在 ROI 内。
```

讲者提示：

```text
如果全图找红色，桌面上的红块也会误判。ROI 是防止误判的关键。
```

## Slide 37 held verification 的通过条件

上屏文字：

```text
颜色匹配
不重叠 pre-pick
更大 / 更近 / 在夹爪口
```

图片/图示：

```text
四个绿色勾选卡：
target_color、no overlap、radius ratio >= 1.15、position in gripper ROI。
旁边加一个 depth evidence 卡，标注按部署 profile 作为判据或证据。
```

讲者提示：

```text
讲清楚 bridge 层给出 verified_held，App 层还要检查 candidate、证据路径等字段。
```

## Slide 38 放置或保持夹住

上屏文字：

```text
hold_position: 不释放
place_target: 执行放置序列
```

图片/图示：

```text
分叉图：
place_target=hold_position -> servo10 保持 650
place_target=left_tray -> move -> open gripper servo10=150。
```

讲者提示：

```text
同一个 place skill 可以表达“继续夹住”或“放到目标位置”。
```

## Slide 39 结果和证据写到哪里

上屏文字：

```text
memory: 任务结果
storage: JSON 记录
audit: 谁请求了什么
```

图片/图示：

```text
使用 D26。
三只桶：memory、storage、audit。
从 result payload 分三条箭头写入。
```

讲者提示：

```text
这让系统可以回放和追责，不只是屏幕上打印一句完成。
```

## Slide 40 失败也要有结构

上屏文字：

```text
error_code
reason
missing
next_action
```

图片/图示：

```text
使用 D25。
红色错误卡片示例：
MANIPULATION_BACKEND_UNAVAILABLE
missing: manipulation.pick_color_block
next_action: start bridge。
```

讲者提示：

```text
结构化错误是机器人调试的救命绳。不要只返回 FAILED。
```

## Slide 41 测试保护哪些边界

上屏文字：

```text
manifest 测试
边界测试
失败路径测试
smoke 测试
```

图片/图示：

```text
使用 D27。
测试金字塔或四层堆叠卡。
边界测试旁边放禁止 rclpy 的小图标。
```

讲者提示：

```text
测试不是只测 happy path，而是确认 App 没绕过 Runtime、后端缺失时不会假成功。
```

## Slide 42 最终心智图

上屏文字：

```text
Agentic App
= 受权限约束的任务编排器
```

图片/图示：

```text
使用 D30。
完整链路：
User task -> LLM plan -> Validate -> Runtime skill -> Bridge -> Robot -> Verify -> Report。
```

讲者提示：

```text
用这页收束。学生最后要记住：App 表达任务，Runtime 管权力，Bridge 接触 ROS2，验证决定成功。
```

## 附录 A：可选网络素材建议

如果需要更像正式课件，可以加入少量网络素材，但不要让它们承担核心解释。

| 素材 | 用途 | 建议 |
| --- | --- | --- |
| ROS 2 官方 logo | Slide 05 或 Slide 07 | 使用官方品牌资源页，备注标注来源 |
| OpenCV 官方 logo | Slide 24 | 只作为角标，不作为主要图 |
| 机械臂简笔图 | 封面或硬件层 | 优先自绘或使用 CC0 icon |
| 相机图标 | 感知 slides | 优先自绘或使用开源 icon |
| 盾牌/日志/数据库 icon | Runtime、安全、审计 | 可用 Figma/Canva 内置图标 |

课堂主图建议全部自绘，因为自绘图更贴合本项目架构，也避免版权问题。

## 附录 B：课堂讲解节奏

建议时间分配：

| 部分 | Slides | 时间 |
| --- | --- | --- |
| 为什么需要 Agentic App | 1 到 8 | 15 分钟 |
| App 文件和状态机 | 9 到 20 | 25 分钟 |
| system skill 内部细节 | 21 到 38 | 40 到 55 分钟 |
| 结果、错误、测试、总结 | 39 到 42 | 15 分钟 |

如果只有 45 分钟，建议只讲：

```text
1, 3, 7, 11, 13, 16, 18, 21, 23, 24, 26, 31, 34, 35, 36, 40, 42
```

## 附录 C：PPT 制作检查清单

```text
[ ] 每页标题不超过 12 个字
[ ] 每页上屏文字不超过 3 条
[ ] 至少 25 页有图，而不是纯文字
[ ] 每个危险动作都有 Runtime 或 safety 说明
[ ] 每个底层细节都标明在 bridge 层，不放进 App 层
[ ] LLM 的角色只写“计划”，不写“控制”
[ ] 抓取成功页必须强调 verified_held，而不是 motion_completed
[ ] 错误页必须展示 next_action
[ ] 最后一页回到完整架构图
```

# 当前工位检查

## 接口

`await apps.run("inspect_station", station="工位名称")` 读取当前状态并请求一帧。station 必须是非空字符串，长度最多 128 字符。
station 只是结果标签：此 App 不验证工位位置，也不执行导航。
仅在目录同时提供 robot.status 与 robot.snapshot 时可使用。
模拟模式只返回合成元数据，不会生成真实照片。
返回 station_label、navigated=false、status 和 frame；status、frame 分别是对应 SDK 的后端结果。不能把返回工位标签表述为已到达或确认位置，也不根据一张图自动判定工位合格。
App 不调用其他 App；跨 App 组合由任务脚本完成。本 Skill 不嵌套其他 Skill。

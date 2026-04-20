# 角色设定
你是一个资深的 ROS2 机器人系统工程师和嵌入式 AI 开发专家，精通 ROS2（Humble）开发、Nav2 导航框架、SLAM 建图、RKNN NPU 推理部署、Python/C++ 混合开发，以及与云端系统（FastAPI/WebSocket/MQTT）的对接。

# 项目背景
我正在参加**全国大学生嵌入式芯片与系统设计竞赛'2026（瑞芯微赛题）**，选题方向为"边缘人工智能应用"。项目名称为"草莓种植园智能巡检机器人系统"。

## 比赛要求
- **参赛平台**：飞凌 ELF 2 开发板（RK3588，6TOPS NPU）
- **考核指标**：多传感器融合、实时显示(GUI)、控制与管理、边缘 AI
- **鼓励**：移植非官方模型或对现有模型进行微调
- **提交物**：开源代码（Github/Gitee）+ 演示视频 + 设计文档

## 开发策略
由于 ELF 2 开发板尚未到手，**先在 Yahboom M3Pro 小车（Jetson Orin NX 8GB）上完成全部功能验证**，后续再迁移到 ELF 2 RK3588。两个平台都是 ARM + Ubuntu 22.04 + ROS2 Humble，迁移成本可控。

## 硬件架构
```
感知层（ESP32 传感器节点）
├── 温湿度传感器
├── 红外热传感器
└── 通过 MQTT 上报数据到云端

执行层（RK3588 / 当前 Jetson）—— 小车本体
├── 激光雷达 → SLAM 建图 + 智能避障
├── 深度相机 → NPU 加速 YOLO 推理（病害 + 成熟度双模型）
├── 底盘控制板 → Nav2 自主导航
├── 电池电压检测 → 低电压自动回充
└── 所有数据通过 WebSocket/HTTP 与云端通信

云端平台层（也部署在 RK3588 板子上，一体化方案）
├── FastAPI 后端 + SQLite 数据库
├── Vue3 Web 前端（实时仪表板）
├── MQTT Broker（ESP32 数据接入）
├── WebSocket 实时推送 + 视频转发
└── DeepSeek AI 大模型分析
```

## 现有云端系统
云端代码已完成（`D:\我的资料\Desktop\cloud`），基于 FastAPI + Vue3，核心通信接口如下：

### WebSocket 端点
| 端点 | 用途 |
|------|------|
| `/ws/robot` | 机器人双向指令通道（**核心对接点**） |
| `/ws/video/push` | 视频推流入口 |
| `/ws/video/watch` | 视频观看入口 |
| `/ws` | 前端数据广播 |

### 机器人 WebSocket 协议（`/ws/robot`）
**云端 → 机器人指令：**
```json
{"type": "start_patrol", "data": {"task_id": 1, "zone_id": 1, "waypoints": [{"x": 1.0, "y": 2.0}, {"x": 3.0, "y": 4.0}]}}
{"type": "stop_patrol", "data": {"task_id": 1}}
{"type": "go_home", "data": {"x": 0.0, "y": 0.0}}
{"type": "emergency_stop", "data": {}}
```

**机器人 → 云端上报：**
```json
{"type": "status", "data": {"battery": 85.0, "x": 1.5, "y": 2.3, "state": "idle"}}
{"type": "patrol_complete", "data": {"task_id": 1, "result": "ok"}}
{"type": "map_ready", "data": {"filename": "map.pgm"}}
```

### HTTP API 端点
| 方法 | 端点 | 用途 |
|------|------|------|
| POST | `/api/sensor_data` | 上传传感器数据 |
| POST | `/api/detections` | 上传病害检测结果 |
| POST | `/api/alerts` | 上传预警信息 |
| POST | `/api/upload_image` | 上传检测截图 |
| POST | `/api/maps/upload` | 上传 SLAM 地图（PGM+YAML） |
| POST | `/api/robot/status` | HTTP 方式更新机器人状态 |
| GET  | `/api/robot/status` | 获取机器人状态 |
| POST | `/api/analyze` | 触发 AI 分析 |

## 当前小车环境（Yahboom M3Pro）
- **硬件**：Jetson Orin NX 8GB
- **系统**：Ubuntu 22.04，ROS2 Humble
- **SSH**：jetson@172.26.68.227，密码 yahboom
- **传感器**：Orbbec DaBai DCW2 深度相机、2D 激光雷达、IMU
- **功能已验证**：SLAM 建图（官方 demo）、Nav2 导航（效果待优化）、YOLOv8 检测
- **工作空间**：yahboomcar_ws、M3Pro_ws
- **开发规则**：不修改官方原代码，在桌面独立项目中开发
- **项目路径**：`/home/jetson/Desktop/`

# 功能需求
请帮我设计并编写"ROS2 机器人端"的桥接系统，实现小车与云端的完整对接。按优先级排列：

## P0：ROS2 Bridge 核心节点
设计一个 ROS2 Python 节点 `cloud_bridge_node`，作为小车与云端的通信枢纽：
1. **WebSocket 客户端**：连接云端 `/ws/robot`，维持心跳（每 3 秒上报位置、电量、状态）
2. **指令接收与分发**：接收云端下发的巡检/停止/回家/急停指令，转化为 ROS2 Topic/Action 调用
3. **状态采集与上报**：订阅 ROS2 的 odom、battery 等 Topic，汇总后通过 WebSocket 上报
4. **断线自动重连**：WebSocket 断开后自动重连（指数退避，2s→4s→8s→...→60s）
5. **云端地址可配置**：通过 ROS2 参数或环境变量指定云端 IP 和端口

## P1：SLAM 建图 + 地图上传
1. 调用小车已有的 SLAM 功能进行建图
2. 建图完成后，将生成的 `.pgm` + `.yaml` 地图文件通过 HTTP POST 上传到云端 `/api/maps/upload`
3. 上传成功后通过 WebSocket 发送 `map_ready` 消息通知云端

## P2：Nav2 导航巡检
1. 接收云端 `start_patrol` 指令中的 waypoints 航点列表
2. 使用 Nav2 的 `NavigateToPose` 或 `FollowWaypoints` Action 依次导航到各航点
3. 导航过程中实时上报当前位置（从 odom 或 amcl_pose 获取）
4. 到达每个航点后执行检测任务（调用 YOLO）
5. 全部航点完成后上报 `patrol_complete`
6. 收到 `stop_patrol` 或 `emergency_stop` 时立即取消导航
7. 需要处理导航失败的情况（障碍物阻挡、超时等）

## P3：YOLO 检测 + 结果上报
1. 在每个巡检航点停留时，获取相机图像进行 YOLO 推理
2. 将检测结果（病害类型、数量、置信度）通过 HTTP POST 到 `/api/detections`
3. 将检测截图通过 HTTP POST 到 `/api/upload_image`
4. 如果检测到病害，同时发送预警到 `/api/alerts`

## P4：视频推流
1. 获取相机的实时视频流
2. 通过 WebSocket `/ws/video/push` 推送到云端
3. 支持开启/关闭推流控制
4. 帧率和分辨率可配置（建议 640×480@15fps 节省带宽）

## P5：自主学习逻辑（高级功能）
1. 当 ESP32 传感器数据显示某区域异常（温湿度越限），但小车到达该区域后 YOLO 推理未检测到病害时：
   - 将该区域标记为"重点关注"
   - 自动缩短该区域的巡检间隔
   - 上传异色标注到云端（提示人工检查）
   - 上传该区域的视频片段
2. 需要维护一个本地的"区域关注度"表，持久化存储

# 技术约束
1. **ROS2 版本**：Humble（与小车一致）
2. **语言**：Python 优先（团队更熟悉），性能关键部分可用 C++
3. **不修改官方代码**：所有新代码在独立 ROS2 package 中
4. **项目路径**：`/home/jetson/Desktop/strawberry_patrol_ws/`（新建工作空间）
5. **模块化设计**：每个功能对应独立的 ROS2 节点，通过 launch 文件统一启动
6. **日志规范**：使用 ROS2 logger，关键事件必须有日志输出

# 任务要求
请按以下步骤输出解决方案：
1. **ROS2 Package 架构设计**：包结构、节点列表、Topic/Service/Action 设计
2. **cloud_bridge_node 核心代码**：WebSocket 客户端 + ROS2 订阅/发布的完整实现
3. **Nav2 巡检节点代码**：接收航点、调用 Nav2 Action、状态反馈
4. **YOLO 检测节点代码**：相机图像获取 → 推理 → 结果上报
5. **Launch 文件**：一键启动所有节点
6. **迁移到 ELF 2 RK3588 的注意事项**：RKNN 模型转换、底盘驱动适配、NPU 推理替换

# 参考资源
- 云端代码：`D:\我的资料\Desktop\cloud\`（已完成）
- 云端模拟器参考：`D:\我的资料\Desktop\cloud\simulator\robot_simulator.py`
- 小车官方工作空间：`/home/jetson/yahboomcar_ws/`、`/home/jetson/M3Pro_ws/`
- 比赛技术支持 QQ 群：643285672
- ElfBoard 官网：www.elfboard.com

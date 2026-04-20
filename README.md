# Cloud-Edge-AgriInspect

## 基于云边端协同的智慧农园自主巡检与诊断系统

本项目针对智慧农业场景，开发了一套基于云边端协同的智能巡检系统。系统由物联网节点、边缘AI巡检小车与云端统筹平台构成。

### 系统架构

```
┌──────────────────────┐         WebSocket          ┌──────────────────────┐
│  边缘巡检小车         │ ◄══════════════════════► │  云端服务器            │
│  (ROS2 + Nav2)       │   ws://<IP>:8000/ws/robot │  (FastAPI + SQLite)  │
│  SLAM / Navigation   │                           │  Web UI (Vue3)       │
│  YOLO AI Inference   │         MQTT (1883)       │                      │
│  bridge_node.py      │   ┌───────────────────┐   │  MQTT Client         │
│                      │   │  IoT Sensor Node  │──►│  AI Analyzer         │
└──────────┬───────────┘   └───────────────────┘   └──────────┬───────────┘
           │ ROS2 DDS                                          │
┌──────────▼───────────┐                           ┌──────────▼───────────┐
│  RViz2 Visualization │                           │  Browser Dashboard   │
└──────────────────────┘                           └──────────────────────┘
```

### 核心功能

- **自主建图与导航** — SLAM Toolbox 建图 + Nav2 自主导航避障
- **云端路径规划** — Web UI 绘制巡检路径，一键下发到小车
- **AMCL 自动定位** — 全局定位 + 自旋收敛，无需手动标定
- **地图管理** — 支持从边缘端拉取/上传/切换地图
- **预置点巡检** — 保存关键位置，支持定时/随机巡航
- **传感器监控** — ESP32 物联网节点实时上报环境数据 (MQTT)
- **AI 诊断** — 大模型 API 结合多模态数据生成农业建议
- **IP 自动发现** — 热点网络 IP 变动自动适配
- **一键启动** — Windows 双击 bat 完成全部部署和启动

### 技术栈

| 层 | 技术 |
|---|---|
| 边缘端 | ROS2 Humble, Nav2, SLAM Toolbox, Python, YOLOv8 |
| 云端 | FastAPI, SQLite, WebSocket, MQTT, Vue3, DeepSeek API |
| 物联网 | ESP32, MQTT, 温湿度/光照/CO2 传感器 |
| 平台 | Yahboom M3Pro (Jetson Orin NX / RK3588 ELF2) |

### 快速开始

**导航演示（已有地图）**

```
1. 小车开机，等待 30 秒
2. Windows 双击 start_demo_nav.bat
3. 浏览器打开 http://localhost:8000
```

**建图 → 导航完整演示**

```
1. 小车开机，等待 30 秒
2. Windows 双击 start_demo_slam.bat
3. 手柄遥控小车建图
4. SSH 到小车: ./start_nav.sh switch-nav
5. 浏览器发送导航目标
```

详细文档见 [工作流程文档.md](工作流程文档.md)

### 项目结构

```
├── cloud/                 云端服务 (FastAPI + Vue3)
├── car/                   边缘端 (ROS2 节点 + 启动脚本)
│   ├── bridge_node.py     ROS2 ↔ 云端 WebSocket 桥接
│   ├── auto_localize.py   AMCL 全局自动定位
│   ├── start_nav.sh       交互式启动脚本
│   └── config/            Nav2 参数
├── auto_discover.py       网络自动发现
├── start_demo_nav.bat     一键导航演示
├── start_demo_slam.bat    一键建图演示
└── deploy_car.bat         部署到边缘端
```

### License

MIT

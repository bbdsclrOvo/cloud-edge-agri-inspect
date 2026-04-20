"""
MQTT 客户端模块（paho-mqtt + 后台线程，兼容 Windows）
订阅 ESP32 传感器数据，解析入库并广播到前端
发布指令到 ESP32 设备

Topic 设计:
  strawberry/esp32/{device_id}/sensor   ← ESP32 上报传感器数据
  strawberry/esp32/{device_id}/status   ← ESP32 上报在线状态
  strawberry/cloud/command/{device_id}  → 云端下发指令到 ESP32
"""
import json
import asyncio
import datetime
import threading
import paho.mqtt.client as paho_mqtt

import database as db
from config import MQTT_BROKER, MQTT_PORT, MQTT_TOPIC_PREFIX, MQTT_COMMAND_PREFIX
from ws_manager import manager

# ESP32 设备在线状态缓存
esp32_online: dict[str, bool] = {}

# paho-mqtt 客户端引用
_mqtt_client: paho_mqtt.Client | None = None

# 主线程的 asyncio 事件循环（用于从 MQTT 回调线程调度协程）
_main_loop: asyncio.AbstractEventLoop | None = None


def get_zone_by_device(device_id: str) -> int:
    """根据 ESP32 device_id 查找对应的 zone_id"""
    zones = db.get_zones()
    for z in zones:
        if z.get("esp32_device_id") == device_id:
            return z["id"]
    return 0


def _schedule(coro):
    """从 MQTT 回调线程安全地调度协程到主事件循环"""
    if _main_loop and _main_loop.is_running():
        asyncio.run_coroutine_threadsafe(coro, _main_loop)


async def handle_sensor_message(device_id: str, payload: dict):
    """处理 ESP32 传感器数据"""
    zone_id = get_zone_by_device(device_id)

    record = {
        "zone_id": zone_id,
        "temperature": payload.get("temperature", payload.get("temp", 0)),
        "humidity": payload.get("humidity", payload.get("humi", 0)),
        "light": payload.get("light", 0),
        "co2": payload.get("co2", 0),
    }
    db.insert_sensor([record])

    # 广播到前端
    latest = db.get_latest_sensor(zone_id=zone_id if zone_id else None)
    latest["zone_id"] = zone_id
    latest["device_id"] = device_id
    await manager.broadcast({"type": "sensor_update", "data": latest})

    # 阈值检查
    await check_thresholds(zone_id, record, device_id)


async def check_thresholds(zone_id: int, record: dict, device_id: str):
    """检查传感器数据是否超出阈值，超出则生成预警"""
    if zone_id == 0:
        return
    thresholds = db.get_zone_thresholds(zone_id)
    if not thresholds or not thresholds.get("enabled"):
        return

    alerts = []
    temp = record.get("temperature", 0)
    humi = record.get("humidity", 0)

    if temp < thresholds["temp_min"]:
        alerts.append(f"温度过低 {temp:.1f}°C (下限 {thresholds['temp_min']}°C)")
    elif temp > thresholds["temp_max"]:
        alerts.append(f"温度过高 {temp:.1f}°C (上限 {thresholds['temp_max']}°C)")

    if humi < thresholds["humi_min"]:
        alerts.append(f"湿度过低 {humi:.1f}% (下限 {thresholds['humi_min']}%)")
    elif humi > thresholds["humi_max"]:
        alerts.append(f"湿度过高 {humi:.1f}% (上限 {thresholds['humi_max']}%)")

    for msg in alerts:
        now = datetime.datetime.now().strftime("%m-%d %H:%M:%S")
        alert_record = {
            "zone_id": zone_id,
            "time": now,
            "title": "阈值告警",
            "message": f"[{device_id}] {msg}",
            "level": "warning",
        }
        db.insert_alerts([alert_record])
        await manager.broadcast({"type": "new_alert", "data": alert_record})


async def handle_status_message(device_id: str, payload: dict):
    """处理 ESP32 在线状态"""
    online = payload.get("online", True)
    esp32_online[device_id] = online
    await manager.broadcast({
        "type": "esp32_status",
        "data": {"device_id": device_id, "online": online}
    })


async def publish_command(device_id: str, command: dict):
    """向 ESP32 设备发布指令"""
    if _mqtt_client is None or not _mqtt_client.is_connected():
        return False
    topic = f"{MQTT_COMMAND_PREFIX}/{device_id}"
    try:
        _mqtt_client.publish(topic, json.dumps(command))
        print(f"MQTT 发布指令到 {topic}: {command}")
        return True
    except Exception as e:
        print(f"MQTT 发布指令失败: {e}")
        return False


# ── paho-mqtt 回调（在 MQTT 线程中执行） ──

def _on_connect(client, userdata, flags, reason_code, properties=None):
    """连接成功回调"""
    print(f"MQTT 已连接: {MQTT_BROKER}:{MQTT_PORT}")
    # 订阅所有 ESP32 topic
    client.subscribe(f"{MQTT_TOPIC_PREFIX}/+/sensor")
    client.subscribe(f"{MQTT_TOPIC_PREFIX}/+/status")
    print(f"MQTT 已订阅: {MQTT_TOPIC_PREFIX}/+/sensor, +/status")
    _schedule(manager.broadcast({"type": "mqtt_status", "data": {"connected": True}}))


def _on_disconnect(client, userdata, flags, reason_code, properties=None):
    """断开连接回调"""
    print(f"MQTT 连接断开 (rc={reason_code})，将自动重连...")
    _schedule(manager.broadcast({"type": "mqtt_status", "data": {"connected": False}}))


def _on_message(client, userdata, msg):
    """收到消息回调"""
    topic = msg.topic
    try:
        payload = json.loads(msg.payload.decode())
    except (json.JSONDecodeError, UnicodeDecodeError):
        print(f"MQTT 无效消息: {topic}")
        return

    # 解析 device_id: strawberry/esp32/{device_id}/sensor
    parts = topic.split("/")
    if len(parts) >= 4:
        device_id = parts[2]
        msg_type = parts[3]

        if msg_type == "sensor":
            _schedule(handle_sensor_message(device_id, payload))
        elif msg_type == "status":
            _schedule(handle_status_message(device_id, payload))


async def mqtt_loop():
    """启动 MQTT 客户端（paho-mqtt 在后台线程中运行）"""
    global _mqtt_client, _main_loop

    _main_loop = asyncio.get_running_loop()

    client = paho_mqtt.Client(
        paho_mqtt.CallbackAPIVersion.VERSION2,
        client_id="cloud_server",
    )
    client.on_connect = _on_connect
    client.on_disconnect = _on_disconnect
    client.on_message = _on_message
    client.reconnect_delay_set(min_delay=2, max_delay=60)

    try:
        client.connect(MQTT_BROKER, MQTT_PORT, keepalive=60)
    except Exception as e:
        print(f"MQTT 初始连接失败: {e}，将在后台重试...")

    _mqtt_client = client
    # loop_start() 在后台线程中运行网络循环，自动重连
    client.loop_start()

    try:
        # 保持协程存活，直到被取消
        while True:
            await asyncio.sleep(3600)
    except asyncio.CancelledError:
        client.loop_stop()
        client.disconnect()
        _mqtt_client = None
        print("MQTT 客户端已停止")


def get_mqtt_status() -> dict:
    """获取 MQTT 连接状态"""
    return {
        "connected": _mqtt_client is not None and _mqtt_client.is_connected(),
        "broker": f"{MQTT_BROKER}:{MQTT_PORT}",
        "esp32_devices": esp32_online,
    }

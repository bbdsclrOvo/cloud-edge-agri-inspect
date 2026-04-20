"""
全局配置 - 整合 auto_discover 自动获取 Jetson IP
"""
import os
import sys
import json

# ── 服务端口 ──
SERVER_HOST = "0.0.0.0"
SERVER_PORT = 8000

# ── 数据库 ──
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cloud.db")

# ── MQTT（ESP32 通信） ──
MQTT_BROKER = os.environ.get("MQTT_BROKER", "localhost")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
MQTT_TOPIC_PREFIX = "strawberry/esp32"
MQTT_COMMAND_PREFIX = "strawberry/cloud/command"
MQTT_ENABLED = os.environ.get("MQTT_ENABLED", "true").lower() == "true"

# ── AI API ──
AI_API_KEY = os.environ.get("AI_API_KEY", "")
AI_API_BASE = os.environ.get("AI_API_BASE", "https://api.deepseek.com/v1")
AI_MODEL = os.environ.get("AI_MODEL", "deepseek-chat")

# ── 默认阈值 ──
DEFAULT_THRESHOLDS = {
    "temp_min": 18.0,
    "temp_max": 28.0,
    "humi_min": 50.0,
    "humi_max": 75.0,
}

# ── Jetson 连接（地图拉取用） ──
# 优先从 auto_discover 缓存读取，否则用默认值
_JETSON_DEFAULT_HOST = "10.243.89.227"
_CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".last_network")
try:
    if os.path.exists(_CACHE_FILE):
        with open(_CACHE_FILE, "r") as _f:
            _cache = json.load(_f)
            _JETSON_DEFAULT_HOST = _cache.get("jetson_ip", _JETSON_DEFAULT_HOST)
except Exception:
    pass

JETSON_HOST = os.environ.get("JETSON_HOST", _JETSON_DEFAULT_HOST)
JETSON_PORT = int(os.environ.get("JETSON_PORT", "22"))
JETSON_USER = os.environ.get("JETSON_USER", "jetson")
JETSON_PASSWORD = os.environ.get("JETSON_PASSWORD", "yahboom")
JETSON_MAP_DIR = os.environ.get("JETSON_MAP_DIR", "/home/jetson/Desktop/strawberry_patrol/maps")

# ── 上传目录 ──
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
IMAGE_DIR = os.path.join(UPLOAD_DIR, "images")
VIDEO_DIR = os.path.join(UPLOAD_DIR, "videos")
MAP_DIR = os.path.join(BASE_DIR, "maps")
STATIC_DIR = os.path.join(BASE_DIR, "static")

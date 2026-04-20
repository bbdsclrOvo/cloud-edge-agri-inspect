"""
SQLite 数据库模块
扩展版：支持多园区、巡检任务、地图、机器人状态
"""
import sqlite3
import datetime
from config import DB_PATH


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    """建表（IF NOT EXISTS）"""
    conn = get_db()

    # ── 园区表 ──
    conn.execute("""CREATE TABLE IF NOT EXISTS zones (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        description TEXT DEFAULT '',
        esp32_device_id TEXT DEFAULT '',
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )""")

    # ── 传感器数据（增加 zone_id） ──
    conn.execute("""CREATE TABLE IF NOT EXISTS sensor_data (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        remote_id INTEGER,
        zone_id INTEGER DEFAULT 0,
        temperature REAL, humidity REAL, light REAL, co2 REAL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )""")

    # ── 检测记录（增加 zone_id） ──
    conn.execute("""CREATE TABLE IF NOT EXISTS detections (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        remote_id INTEGER,
        zone_id INTEGER DEFAULT 0,
        time TEXT, type TEXT, result TEXT, conf TEXT,
        maturity TEXT, rc TEXT, disease_count INTEGER, maturity_count INTEGER,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )""")

    # ── 分析结果 ──
    conn.execute("""CREATE TABLE IF NOT EXISTS analysis (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        remote_id INTEGER,
        detection_time TEXT, content TEXT, model TEXT, tokens INTEGER,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )""")

    # ── 预警（增加 zone_id） ──
    conn.execute("""CREATE TABLE IF NOT EXISTS alerts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        remote_id INTEGER,
        zone_id INTEGER DEFAULT 0,
        time TEXT, title TEXT, message TEXT, level TEXT DEFAULT 'warning',
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )""")

    # ── 园区阈值配置 ──
    conn.execute("""CREATE TABLE IF NOT EXISTS zone_thresholds (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        zone_id INTEGER NOT NULL,
        temp_min REAL DEFAULT 18.0,
        temp_max REAL DEFAULT 28.0,
        humi_min REAL DEFAULT 50.0,
        humi_max REAL DEFAULT 75.0,
        enabled INTEGER DEFAULT 1,
        UNIQUE(zone_id)
    )""")

    # ── 定时巡检 ──
    conn.execute("""CREATE TABLE IF NOT EXISTS patrol_schedules (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        zone_id INTEGER NOT NULL,
        cron_expr TEXT DEFAULT '0 8 * * *',
        enabled INTEGER DEFAULT 1,
        last_run DATETIME,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )""")

    # ── 巡检任务记录 ──
    conn.execute("""CREATE TABLE IF NOT EXISTS patrol_tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        zone_id INTEGER DEFAULT 0,
        type TEXT DEFAULT 'manual',
        status TEXT DEFAULT 'pending',
        path_data_json TEXT DEFAULT '[]',
        result TEXT DEFAULT '',
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )""")

    # ── 保存的路径 ──
    conn.execute("""CREATE TABLE IF NOT EXISTS patrol_paths (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        zone_id INTEGER DEFAULT 0,
        name TEXT DEFAULT '',
        waypoints_json TEXT DEFAULT '[]',
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )""")

    # ── 预置点 ──
    conn.execute("""CREATE TABLE IF NOT EXISTS preset_points (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        zone_id INTEGER DEFAULT 0,
        name TEXT NOT NULL,
        x REAL DEFAULT 0.0,
        y REAL DEFAULT 0.0,
        theta REAL DEFAULT 0.0,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )""")

    # ── 地图文件记录 ──
    conn.execute("""CREATE TABLE IF NOT EXISTS maps (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        zone_id INTEGER DEFAULT 0,
        filename TEXT NOT NULL,
        resolution REAL DEFAULT 0.05,
        origin_x REAL DEFAULT 0.0,
        origin_y REAL DEFAULT 0.0,
        width INTEGER DEFAULT 0,
        height INTEGER DEFAULT 0,
        uploaded_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )""")
    map_columns = [row[1] for row in conn.execute("PRAGMA table_info(maps)").fetchall()]
    if "zone_id" not in map_columns:
        conn.execute("ALTER TABLE maps ADD COLUMN zone_id INTEGER DEFAULT 0")

    # ── 机器人状态快照 ──
    conn.execute("""CREATE TABLE IF NOT EXISTS robot_status (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        battery REAL DEFAULT 100.0,
        position_x REAL DEFAULT 0.0,
        position_y REAL DEFAULT 0.0,
        state TEXT DEFAULT 'idle',
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )""")

    conn.commit()
    conn.close()
    print(f"数据库就绪: {DB_PATH}")


# ══════════════════════════════════════
# 园区 CRUD
# ══════════════════════════════════════

def insert_zone(name: str, description: str = "", esp32_device_id: str = "") -> int:
    conn = get_db()
    cur = conn.execute(
        "INSERT INTO zones (name, description, esp32_device_id) VALUES (?,?,?)",
        (name, description, esp32_device_id)
    )
    zone_id = cur.lastrowid
    # 同时创建默认阈值
    conn.execute(
        "INSERT OR IGNORE INTO zone_thresholds (zone_id) VALUES (?)", (zone_id,)
    )
    conn.commit()
    conn.close()
    return zone_id


def get_zones():
    conn = get_db()
    rows = conn.execute("SELECT * FROM zones ORDER BY id").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_zone(zone_id: int):
    conn = get_db()
    row = conn.execute("SELECT * FROM zones WHERE id=?", (zone_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def update_zone(zone_id: int, name: str, description: str, esp32_device_id: str):
    conn = get_db()
    conn.execute(
        "UPDATE zones SET name=?, description=?, esp32_device_id=? WHERE id=?",
        (name, description, esp32_device_id, zone_id)
    )
    conn.commit()
    conn.close()


def delete_zone(zone_id: int):
    conn = get_db()
    conn.execute("DELETE FROM zones WHERE id=?", (zone_id,))
    conn.execute("DELETE FROM zone_thresholds WHERE zone_id=?", (zone_id,))
    conn.commit()
    conn.close()


# ══════════════════════════════════════
# 传感器数据
# ══════════════════════════════════════

def insert_sensor(records: list) -> int:
    conn = get_db()
    count = 0
    for r in records:
        conn.execute(
            "INSERT INTO sensor_data (remote_id, zone_id, temperature, humidity, light, co2) VALUES (?,?,?,?,?,?)",
            (r.get("id"), r.get("zone_id", 0), r.get("temperature", 0),
             r.get("humidity", 0), r.get("light", 0), r.get("co2", 0))
        )
        count += 1
    conn.commit()
    conn.close()
    return count


def get_latest_sensor(zone_id: int = None):
    conn = get_db()
    if zone_id is not None:
        row = conn.execute(
            "SELECT * FROM sensor_data WHERE zone_id=? ORDER BY id DESC LIMIT 1",
            (zone_id,)
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT * FROM sensor_data ORDER BY id DESC LIMIT 1"
        ).fetchone()
    conn.close()
    return dict(row) if row else {}


def get_sensor_history(limit=100, zone_id: int = None):
    conn = get_db()
    if zone_id is not None:
        rows = conn.execute(
            "SELECT temperature, humidity, light, co2, created_at FROM sensor_data "
            "WHERE zone_id=? ORDER BY id DESC LIMIT ?",
            (zone_id, limit)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT temperature, humidity, light, co2, created_at FROM sensor_data "
            "ORDER BY id DESC LIMIT ?",
            (limit,)
        ).fetchall()
    conn.close()
    return [dict(r) for r in reversed(rows)]


# ══════════════════════════════════════
# 检测记录
# ══════════════════════════════════════

def insert_detections(records: list) -> int:
    conn = get_db()
    count = 0
    for r in records:
        conn.execute(
            "INSERT INTO detections (remote_id, zone_id, time, type, result, conf, maturity, rc, disease_count, maturity_count) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (r.get("id"), r.get("zone_id", 0), r.get("time"), r.get("type"),
             r.get("result"), r.get("conf"), r.get("maturity"), r.get("rc"),
             r.get("disease_count", 0), r.get("maturity_count", 0))
        )
        count += 1
    conn.commit()
    conn.close()
    return count


def get_detections(limit=50, zone_id: int = None):
    conn = get_db()
    if zone_id is not None:
        rows = conn.execute(
            "SELECT * FROM detections WHERE zone_id=? ORDER BY id DESC LIMIT ?",
            (zone_id, limit)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM detections ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ══════════════════════════════════════
# 分析结果
# ══════════════════════════════════════

def insert_analysis(records: list) -> int:
    conn = get_db()
    count = 0
    for r in records:
        conn.execute(
            "INSERT INTO analysis (remote_id, detection_time, content, model, tokens) VALUES (?,?,?,?,?)",
            (r.get("id"), r.get("detection_time"), r.get("content"),
             r.get("model"), r.get("tokens", 0))
        )
        count += 1
    conn.commit()
    conn.close()
    return count


def get_latest_analysis():
    conn = get_db()
    row = conn.execute("SELECT content FROM analysis ORDER BY id DESC LIMIT 1").fetchone()
    conn.close()
    return row["content"] if row else ""


# ══════════════════════════════════════
# 预警
# ══════════════════════════════════════

def insert_alerts(records: list) -> int:
    conn = get_db()
    count = 0
    for r in records:
        conn.execute(
            "INSERT INTO alerts (remote_id, zone_id, time, title, message, level) VALUES (?,?,?,?,?,?)",
            (r.get("id"), r.get("zone_id", 0), r.get("time"), r.get("title"),
             r.get("message"), r.get("level", "warning"))
        )
        count += 1
    conn.commit()
    conn.close()
    return count


def get_alerts(limit=30, zone_id: int = None):
    conn = get_db()
    if zone_id is not None:
        rows = conn.execute(
            "SELECT * FROM alerts WHERE zone_id=? ORDER BY id DESC LIMIT ?",
            (zone_id, limit)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM alerts ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ══════════════════════════════════════
# 病害统计 & AI 数据
# ══════════════════════════════════════

def get_disease_stats():
    conn = get_db()
    rows = conn.execute(
        "SELECT result, COUNT(*) as cnt FROM detections WHERE disease_count > 0 AND result IS NOT NULL "
        "GROUP BY result ORDER BY cnt DESC LIMIT 10"
    ).fetchall()
    conn.close()
    return {r["result"]: r["cnt"] for r in rows} if rows else {}


def get_recent_for_ai(n=10):
    conn = get_db()
    sensors = conn.execute(
        "SELECT temperature, humidity, light, co2, created_at FROM sensor_data ORDER BY id DESC LIMIT ?",
        (n,)
    ).fetchall()
    detections = conn.execute(
        "SELECT time, type, result, conf, disease_count, maturity FROM detections ORDER BY id DESC LIMIT ?",
        (n,)
    ).fetchall()
    conn.close()
    return {
        "sensors": [dict(r) for r in sensors],
        "detections": [dict(r) for r in detections]
    }


def get_counts():
    conn = get_db()
    s = conn.execute("SELECT COUNT(*) FROM sensor_data").fetchone()[0]
    d = conn.execute("SELECT COUNT(*) FROM detections").fetchone()[0]
    a = conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0]
    conn.close()
    return {"sensor": s, "detection": d, "alert": a}


# ══════════════════════════════════════
# 阈值配置
# ══════════════════════════════════════

def get_zone_thresholds(zone_id: int):
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM zone_thresholds WHERE zone_id=?", (zone_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def upsert_zone_thresholds(zone_id: int, temp_min: float, temp_max: float,
                           humi_min: float, humi_max: float, enabled: int = 1):
    conn = get_db()
    conn.execute(
        "INSERT INTO zone_thresholds (zone_id, temp_min, temp_max, humi_min, humi_max, enabled) "
        "VALUES (?,?,?,?,?,?) "
        "ON CONFLICT(zone_id) DO UPDATE SET temp_min=?, temp_max=?, humi_min=?, humi_max=?, enabled=?",
        (zone_id, temp_min, temp_max, humi_min, humi_max, enabled,
         temp_min, temp_max, humi_min, humi_max, enabled)
    )
    conn.commit()
    conn.close()


# ══════════════════════════════════════
# 巡检任务（骨架）
# ══════════════════════════════════════

def insert_patrol_task(zone_id: int, task_type: str = "manual",
                       path_data_json: str = "[]") -> int:
    conn = get_db()
    cur = conn.execute(
        "INSERT INTO patrol_tasks (zone_id, type, status, path_data_json) VALUES (?,?,?,?)",
        (zone_id, task_type, "pending", path_data_json)
    )
    task_id = cur.lastrowid
    conn.commit()
    conn.close()
    return task_id


def update_patrol_task_status(task_id: int, status: str, result: str = ""):
    conn = get_db()
    conn.execute(
        "UPDATE patrol_tasks SET status=?, result=? WHERE id=?",
        (status, result, task_id)
    )
    conn.commit()
    conn.close()


def get_patrol_tasks(limit=50, zone_id: int = None):
    conn = get_db()
    if zone_id is not None:
        rows = conn.execute(
            "SELECT * FROM patrol_tasks WHERE zone_id=? ORDER BY id DESC LIMIT ?",
            (zone_id, limit)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM patrol_tasks ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ══════════════════════════════════════
# 路径管理（骨架）
# ══════════════════════════════════════

def save_patrol_path(zone_id: int, name: str, waypoints_json: str) -> int:
    conn = get_db()
    cur = conn.execute(
        "INSERT INTO patrol_paths (zone_id, name, waypoints_json) VALUES (?,?,?)",
        (zone_id, name, waypoints_json)
    )
    path_id = cur.lastrowid
    conn.commit()
    conn.close()
    return path_id


def get_patrol_paths(zone_id: int = None):
    conn = get_db()
    if zone_id is not None:
        rows = conn.execute(
            "SELECT * FROM patrol_paths WHERE zone_id=? ORDER BY id", (zone_id,)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM patrol_paths ORDER BY id").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def delete_patrol_path(path_id: int):
    conn = get_db()
    conn.execute("DELETE FROM patrol_paths WHERE id=?", (path_id,))
    conn.commit()
    conn.close()


def save_preset_point(zone_id: int, name: str, x: float, y: float, theta: float = 0.0) -> int:
    conn = get_db()
    cur = conn.execute(
        "INSERT INTO preset_points (zone_id, name, x, y, theta) VALUES (?,?,?,?,?)",
        (zone_id, name, x, y, theta)
    )
    point_id = cur.lastrowid
    conn.commit()
    conn.close()
    return point_id


def get_preset_points(zone_id: int = None):
    conn = get_db()
    if zone_id is not None:
        rows = conn.execute(
            "SELECT * FROM preset_points WHERE zone_id=? ORDER BY id", (zone_id,)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM preset_points ORDER BY id").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def delete_preset_point(point_id: int):
    conn = get_db()
    conn.execute("DELETE FROM preset_points WHERE id=?", (point_id,))
    conn.commit()
    conn.close()


# ══════════════════════════════════════
# 地图（骨架）
# ══════════════════════════════════════

def insert_map(filename: str, resolution: float = 0.05,
               origin_x: float = 0, origin_y: float = 0,
               width: int = 0, height: int = 0,
               zone_id: int = 0) -> int:
    conn = get_db()
    cur = conn.execute(
        "INSERT INTO maps (zone_id, filename, resolution, origin_x, origin_y, width, height) VALUES (?,?,?,?,?,?,?)",
        (zone_id, filename, resolution, origin_x, origin_y, width, height)
    )
    map_id = cur.lastrowid
    conn.commit()
    conn.close()
    return map_id


def get_maps(zone_id: int = None):
    conn = get_db()
    if zone_id is not None:
        rows = conn.execute("SELECT * FROM maps WHERE zone_id=? ORDER BY id DESC", (zone_id,)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM maps ORDER BY id DESC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_latest_map(zone_id: int = None):
    conn = get_db()
    if zone_id is not None:
        row = conn.execute("SELECT * FROM maps WHERE zone_id=? ORDER BY id DESC LIMIT 1", (zone_id,)).fetchone()
    else:
        row = conn.execute("SELECT * FROM maps ORDER BY id DESC LIMIT 1").fetchone()
    conn.close()
    return dict(row) if row else None


# ══════════════════════════════════════
# 机器人状态
# ══════════════════════════════════════

def upsert_robot_status(battery: float, x: float, y: float, state: str):
    conn = get_db()
    row = conn.execute("SELECT id FROM robot_status LIMIT 1").fetchone()
    if row:
        conn.execute(
            "UPDATE robot_status SET battery=?, position_x=?, position_y=?, state=?, "
            "updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (battery, x, y, state, row["id"])
        )
    else:
        conn.execute(
            "INSERT INTO robot_status (battery, position_x, position_y, state) VALUES (?,?,?,?)",
            (battery, x, y, state)
        )
    conn.commit()
    conn.close()


def get_robot_status():
    conn = get_db()
    row = conn.execute("SELECT * FROM robot_status ORDER BY id DESC LIMIT 1").fetchone()
    conn.close()
    return dict(row) if row else {"battery": 0, "position_x": 0, "position_y": 0, "state": "offline"}


# 测试
if __name__ == "__main__":
    init_db()
    print("统计:", get_counts())

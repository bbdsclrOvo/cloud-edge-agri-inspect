"""
巡检任务 API
"""
import json
import random

from fastapi import APIRouter

import database as db
from models import PatrolTaskCreate, PatrolPathCreate, PresetPointCreate, RandomPatrolCreate
from ws_manager import robot_manager

router = APIRouter(prefix="/api/patrol", tags=["patrol"])


@router.get("/tasks")
def list_tasks(zone_id: int = None, limit: int = 50):
    """获取巡检任务列表"""
    return {"ok": True, "tasks": db.get_patrol_tasks(limit, zone_id)}


@router.post("/tasks")
async def create_task(task: PatrolTaskCreate):
    """创建巡检任务，下发至机器人"""
    task_id = db.insert_patrol_task(task.zone_id, task.type, task.path_data_json)
    waypoints = json.loads(task.path_data_json)
    # 向机器人下发指令
    sent = await robot_manager.send_command({
        "type": "start_patrol",
        "data": {"task_id": task_id, "zone_id": task.zone_id, "waypoints": waypoints}
    })
    if sent:
        db.update_patrol_task_status(task_id, "running")
    return {"ok": True, "task_id": task_id, "sent": sent}


@router.get("/paths")
def list_paths(zone_id: int = None):
    """获取保存的路径列表"""
    return {"ok": True, "paths": db.get_patrol_paths(zone_id)}


@router.post("/paths")
def save_path(path: PatrolPathCreate):
    """保存巡检路径"""
    path_id = db.save_patrol_path(path.zone_id, path.name, path.waypoints_json)
    return {"ok": True, "id": path_id}


@router.delete("/paths/{path_id}")
def delete_path(path_id: int):
    """删除巡检路径"""
    db.delete_patrol_path(path_id)
    return {"ok": True}


@router.get("/preset_points")
def list_preset_points(zone_id: int = None):
    """获取预置点列表"""
    return {"ok": True, "points": db.get_preset_points(zone_id)}


@router.post("/preset_points")
def save_preset_point(point: PresetPointCreate):
    """保存预置点"""
    point_id = db.save_preset_point(point.zone_id, point.name, point.x, point.y, point.theta)
    return {"ok": True, "id": point_id}


@router.delete("/preset_points/{point_id}")
def delete_preset_point(point_id: int):
    """删除预置点"""
    db.delete_preset_point(point_id)
    return {"ok": True}


@router.post("/tasks/random")
async def create_random_task(task: RandomPatrolCreate):
    """从预置点集合中随机抽取若干点，生成巡检任务并下发"""
    points = db.get_preset_points(task.zone_id)
    if not points:
        return {"ok": False, "error": "当前园区暂无预置点"}

    count = max(1, min(task.count, len(points)))
    selected = random.sample(points, count)
    waypoints = [
        {"x": p["x"], "y": p["y"], "theta": p.get("theta", 0.0), "name": p.get("name", "")}
        for p in selected
    ]
    path_data_json = json.dumps(waypoints, ensure_ascii=False)
    task_id = db.insert_patrol_task(task.zone_id, "random", path_data_json)

    sent = await robot_manager.send_command({
        "type": "start_patrol",
        "data": {"task_id": task_id, "zone_id": task.zone_id, "waypoints": waypoints}
    })
    if sent:
        db.update_patrol_task_status(task_id, "running")

    return {
        "ok": True,
        "task_id": task_id,
        "sent": sent,
        "requested_count": task.count,
        "selected_count": count,
        "waypoints": waypoints,
    }

#!/usr/bin/env python3
"""
cloud_nav_bridge — 板端 ROS2 ↔ 云端 WebSocket 桥接节点

功能:
  上行: TF(map→base_footprint) 位置 + 导航状态 + AMCL置信度 → 云端
  下行: 云端导航目标/初始位姿/取消 → Nav2 Action / /initialpose

用法:
  export CLOUD_WS_URL=ws://192.168.1.100:8000/ws/robot
  python3 bridge_node.py
"""
import os
import json
import math
import asyncio
import threading

import rclpy
from rclpy.node import Node
from rclpy.action import ActionClient
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy

from geometry_msgs.msg import PoseStamped, PoseWithCovarianceStamped
from nav2_msgs.action import NavigateToPose, FollowWaypoints
from action_msgs.msg import GoalStatus
import tf2_ros

import websockets


CLOUD_WS_URL = os.environ.get("CLOUD_WS_URL", "ws://localhost:8000/ws/robot")
STATUS_INTERVAL = 1.0       # 位置上报间隔(秒)
RECONNECT_DELAY = 3.0       # WebSocket 重连间隔(秒)
NAV2_WAIT_TIMEOUT = 2.0     # Nav2 就绪检测超时(秒)


class CloudNavBridge(Node):
    def __init__(self):
        super().__init__("cloud_nav_bridge")
        self.get_logger().info(f"Cloud Nav Bridge 启动, 目标: {CLOUD_WS_URL}")

        # TF
        self.tf_buffer = tf2_ros.Buffer()
        self.tf_listener = tf2_ros.TransformListener(self.tf_buffer, self)

        # Nav2 Action Client
        self.nav_client = ActionClient(self, NavigateToPose, "navigate_to_pose")

        # FollowWaypoints Action Client (多点导航)
        self.follow_wp_client = ActionClient(self, FollowWaypoints, "follow_waypoints")

        # Initial Pose Publisher
        qos = QoSProfile(
            reliability=ReliabilityPolicy.RELIABLE,
            durability=DurabilityPolicy.TRANSIENT_LOCAL,
            depth=1
        )
        self.initial_pose_pub = self.create_publisher(
            PoseWithCovarianceStamped, "/initialpose", qos
        )

        # AMCL 位姿订阅 — 获取定位置信度
        self._amcl_covariance = None  # 最近一次 AMCL 协方差
        self._amcl_pose = None        # 最近一次 AMCL 位姿
        self.create_subscription(
            PoseWithCovarianceStamped,
            "/amcl_pose",
            self._amcl_pose_cb,
            10
        )

        # 状态
        self.state = "idle"
        self.current_goal_handle = None
        self._wp_goal_handle = None  # FollowWaypoints goal handle
        self._wp_total = 0           # 多点导航总航点数
        self._ws = None
        self._ws_lock = asyncio.Lock()

        # Nav2 就绪状态
        self._nav2_ready = False
        self._tf_ready = False

        # 当前地图文件跟踪（延迟检测，等 map_server 就绪后再查）
        self._current_map = ""
        self._map_detected = False

    def _amcl_pose_cb(self, msg):
        """AMCL 位姿回调 — 提取协方差用于判断定位质量"""
        cov = msg.pose.covariance
        # 取 x, y, yaw 的方差对角线
        self._amcl_covariance = {
            "cov_x": round(cov[0], 6),
            "cov_y": round(cov[7], 6),
            "cov_yaw": round(cov[35], 6),
        }
        self._amcl_pose = {
            "x": round(msg.pose.pose.position.x, 4),
            "y": round(msg.pose.pose.position.y, 4),
        }

    def get_robot_pose(self):
        """从 TF 获取 map→base_footprint 位姿"""
        try:
            t = self.tf_buffer.lookup_transform("map", "base_footprint", rclpy.time.Time())
            x = t.transform.translation.x
            y = t.transform.translation.y
            # yaw from quaternion
            q = t.transform.rotation
            siny = 2.0 * (q.w * q.z + q.x * q.y)
            cosy = 1.0 - 2.0 * (q.y * q.y + q.z * q.z)
            theta = math.atan2(siny, cosy)
            return x, y, theta
        except Exception:
            return None

    def publish_initial_pose(self, x, y, theta):
        """发布 AMCL 初始位姿"""
        msg = PoseWithCovarianceStamped()
        msg.header.frame_id = "map"
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.pose.pose.position.x = float(x)
        msg.pose.pose.position.y = float(y)
        msg.pose.pose.orientation.z = math.sin(float(theta) / 2.0)
        msg.pose.pose.orientation.w = math.cos(float(theta) / 2.0)
        # 默认协方差
        msg.pose.covariance[0] = 0.25
        msg.pose.covariance[7] = 0.25
        msg.pose.covariance[35] = 0.07
        self.initial_pose_pub.publish(msg)
        self.get_logger().info(f"初始位姿已设置: ({x:.2f}, {y:.2f}, {theta:.2f})")

    def check_nav2_ready(self):
        """非阻塞检测 Nav2 action server 是否可用"""
        nav_ok = self.nav_client.server_is_ready()
        wp_ok = self.follow_wp_client.server_is_ready()
        return nav_ok and wp_ok

    async def send_nav_goal(self, x, y, theta):
        """发送 Nav2 导航目标"""
        if not self.nav_client.wait_for_server(timeout_sec=5.0):
            self.get_logger().error("Nav2 Action Server 不可用")
            await self._ws_send({
                "type": "nav_complete",
                "data": {"result": "failed", "reason": "Nav2 server unavailable"}
            })
            return

        goal = NavigateToPose.Goal()
        goal.pose.header.frame_id = "map"
        goal.pose.header.stamp = self.get_clock().now().to_msg()
        goal.pose.pose.position.x = float(x)
        goal.pose.pose.position.y = float(y)
        goal.pose.pose.orientation.z = math.sin(float(theta) / 2.0)
        goal.pose.pose.orientation.w = math.cos(float(theta) / 2.0)

        self.state = "navigating"
        self.get_logger().info(f"导航目标: ({x:.2f}, {y:.2f}, {theta:.2f})")

        send_goal_future = await asyncio.get_event_loop().run_in_executor(
            None,
            lambda: self.nav_client.send_goal_async(
                goal, feedback_callback=self._nav_feedback_cb
            )
        )
        goal_handle = await asyncio.wrap_future(send_goal_future)

        if not goal_handle.accepted:
            self.state = "idle"
            self.get_logger().warn("导航目标被拒绝")
            await self._ws_send({
                "type": "nav_complete",
                "data": {"result": "rejected"}
            })
            return "rejected"

        self.current_goal_handle = goal_handle
        result_future = await asyncio.get_event_loop().run_in_executor(
            None, lambda: goal_handle.get_result_async()
        )
        result = await asyncio.wrap_future(result_future)

        self.current_goal_handle = None
        status = result.status

        if status == GoalStatus.STATUS_SUCCEEDED:
            self.state = "idle"
            self.get_logger().info("导航完成: 已到达")
            await self._ws_send({
                "type": "nav_complete",
                "data": {"result": "succeeded"}
            })
            return "succeeded"
        elif status == GoalStatus.STATUS_CANCELED:
            self.state = "idle"
            self.get_logger().info("导航已取消")
            await self._ws_send({
                "type": "nav_complete",
                "data": {"result": "canceled"}
            })
            return "canceled"

        else:
            self.state = "idle"
            self.get_logger().warn(f"导航失败, status={status}")
            await self._ws_send({
                "type": "nav_complete",
                "data": {"result": "failed", "status": status}
            })

    def _nav_feedback_cb(self, feedback_msg):
        """Nav2 反馈回调 — 在 ROS 线程中"""
        fb = feedback_msg.feedback
        pose = fb.current_pose.pose
        remaining = fb.distance_remaining
        asyncio.run_coroutine_threadsafe(
            self._ws_send({
                "type": "nav_feedback",
                "data": {
                    "x": round(pose.position.x, 4),
                    "y": round(pose.position.y, 4),
                    "distance_remaining": round(remaining, 2),
                }
            }),
            self._loop
        )

    async def cancel_navigation(self):
        """取消当前导航（单点 + 多点）"""
        if self.current_goal_handle:
            self.get_logger().info("取消单点导航...")
            await asyncio.get_event_loop().run_in_executor(
                None, lambda: self.current_goal_handle.cancel_goal_async()
            )

    async def do_patrol(self, waypoints, task_id=None):
        """逐点导航巡检"""
        self.state = "patrolling"
        self.get_logger().info(f"开始巡检, {len(waypoints)} 个路径点")

        for i, wp in enumerate(waypoints):
            x, y = wp["x"], wp["y"]
            theta = wp.get("theta", 0.0)
            self.get_logger().info(f"巡检点 {i+1}/{len(waypoints)}: ({x:.2f}, {y:.2f})")

            await self.send_nav_goal(x, y, theta)

            # 如果导航被取消或失败, 终止巡检
            if self.state == "idle":
                await self._ws_send({
                    "type": "patrol_complete",
                    "data": {"task_id": task_id, "result": "interrupted", "reached": i}
                })
                return

        self.state = "idle"
        await self._ws_send({
            "type": "patrol_complete",
            "data": {"task_id": task_id, "result": "ok"}
        })
        self.get_logger().info("巡检完成")

    async def do_follow_waypoints(self, waypoints, task_id=None):
        """FollowWaypoints 多点导航"""
        if not self.follow_wp_client.wait_for_server(timeout_sec=5.0):
            self.get_logger().error("FollowWaypoints Action Server 不可用")
            await self._ws_send({
                "type": "patrol_complete",
                "data": {"task_id": task_id, "result": "failed",
                         "reason": "FollowWaypoints server unavailable"}
            })
            return

        goal = FollowWaypoints.Goal()
        poses = []
        for wp in waypoints:
            ps = PoseStamped()
            ps.header.frame_id = "map"
            ps.header.stamp = self.get_clock().now().to_msg()
            ps.pose.position.x = float(wp["x"])
            ps.pose.position.y = float(wp["y"])
            theta = float(wp.get("theta", 0.0))
            ps.pose.orientation.z = math.sin(theta / 2.0)
            ps.pose.orientation.w = math.cos(theta / 2.0)
            poses.append(ps)
        goal.poses = poses

        self._wp_total = len(waypoints)
        self.state = "patrolling"
        self.get_logger().info(f"多点导航: {self._wp_total} 个航点")

        send_goal_future = await asyncio.get_event_loop().run_in_executor(
            None,
            lambda: self.follow_wp_client.send_goal_async(
                goal, feedback_callback=self._wp_feedback_cb
            )
        )
        goal_handle = await asyncio.wrap_future(send_goal_future)

        if not goal_handle.accepted:
            self.state = "idle"
            self.get_logger().warn("多点导航目标被拒绝")
            await self._ws_send({
                "type": "patrol_complete",
                "data": {"task_id": task_id, "result": "rejected"}
            })
            return

        self._wp_goal_handle = goal_handle
        result_future = await asyncio.get_event_loop().run_in_executor(
            None, lambda: goal_handle.get_result_async()
        )
        result = await asyncio.wrap_future(result_future)

        self._wp_goal_handle = None
        status = result.status
        missed = list(result.result.missed_waypoints) if hasattr(result.result, 'missed_waypoints') else []

        self.state = "idle"
        if status == GoalStatus.STATUS_SUCCEEDED:
            self.get_logger().info("多点导航完成")
            await self._ws_send({
                "type": "patrol_complete",
                "data": {"task_id": task_id, "result": "ok",
                         "missed_waypoints": missed}
            })
        elif status == GoalStatus.STATUS_CANCELED:
            self.get_logger().info("多点导航已取消")
            await self._ws_send({
                "type": "patrol_complete",
                "data": {"task_id": task_id, "result": "canceled",
                         "missed_waypoints": missed}
            })
        else:
            self.get_logger().warn(f"多点导航失败, status={status}")
            await self._ws_send({
                "type": "patrol_complete",
                "data": {"task_id": task_id, "result": "failed",
                         "status": status, "missed_waypoints": missed}
            })

    def _wp_feedback_cb(self, feedback_msg):
        """FollowWaypoints 反馈回调 — 在 ROS 线程中"""
        current_wp = feedback_msg.feedback.current_waypoint
        asyncio.run_coroutine_threadsafe(
            self._ws_send({
                "type": "waypoint_feedback",
                "data": {"current_waypoint": current_wp,
                         "total": self._wp_total}
            }),
            self._loop
        )

    # ── WebSocket 通信 ──

    async def _ws_send(self, msg):
        async with self._ws_lock:
            if self._ws:
                try:
                    await self._ws.send(json.dumps(msg, ensure_ascii=False))
                except Exception:
                    pass

    async def _status_loop(self):
        """定期上报位置 + Nav2就绪状态 + AMCL置信度"""
        prev_nav2_ready = None
        while True:
            pose = self.get_robot_pose()

            # 检测 TF 是否可用（map→base_footprint 变换存在说明 AMCL 已工作）
            self._tf_ready = pose is not None

            # 检测 Nav2 action server 就绪
            nav2_ready = self.check_nav2_ready()
            if nav2_ready != prev_nav2_ready:
                self._nav2_ready = nav2_ready
                await self._ws_send({
                    "type": "nav_ready",
                    "data": {
                        "ready": nav2_ready,
                        "tf_ready": self._tf_ready,
                    }
                })
                if nav2_ready:
                    self.get_logger().info("Nav2 导航栈就绪")
                prev_nav2_ready = nav2_ready

            # 延迟检测当前地图（等 Nav2 就绪后才查一次）
            if not self._map_detected and nav2_ready:
                try:
                    import subprocess
                    result = subprocess.run(
                        ["ros2", "param", "get", "/map_server", "yaml_filename"],
                        capture_output=True, text=True, timeout=5
                    )
                    if result.returncode == 0 and ":" in result.stdout:
                        self._current_map = result.stdout.strip().split(":", 1)[1].strip()
                        self.get_logger().info(f"当前地图: {self._current_map}")
                        self._map_detected = True
                except Exception:
                    pass

            # 构造当前地图的短名称
            map_name = ""
            if self._current_map:
                map_name = os.path.basename(self._current_map).replace(".yaml", "")

            # 上报位姿
            if pose:
                x, y, theta = pose
                status_data = {
                    "x": round(x, 4),
                    "y": round(y, 4),
                    "theta": round(theta, 4),
                    "state": self.state,
                    "battery": 100,  # TODO: 从实际电池话题获取
                    "nav2_ready": self._nav2_ready,
                    "current_map": map_name,
                }
                # 附加 AMCL 置信度
                if self._amcl_covariance:
                    status_data["amcl"] = self._amcl_covariance
                await self._ws_send({
                    "type": "status",
                    "data": status_data
                })
            else:
                # TF 不可用，仍上报连接状态
                await self._ws_send({
                    "type": "status",
                    "data": {
                        "state": self.state,
                        "battery": 100,
                        "nav2_ready": self._nav2_ready,
                        "tf_ready": False,
                        "current_map": map_name,
                    }
                })

            await asyncio.sleep(STATUS_INTERVAL)

    async def _handle_message(self, raw):
        """处理云端下行消息"""
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            return

        msg_type = msg.get("type", "")
        data = msg.get("data", {})

        if msg_type == "navigate_to":
            x = data.get("x", 0)
            y = data.get("y", 0)
            theta = data.get("theta", 0)
            # 如有正在进行的导航, 先取消
            if self.current_goal_handle:
                await self.cancel_navigation()
                await asyncio.sleep(0.5)
            asyncio.create_task(self.send_nav_goal(x, y, theta))

        elif msg_type == "start_patrol":
            waypoints = data.get("waypoints", [])
            task_id = data.get("task_id")
            if len(waypoints) >= 2:
                if self.current_goal_handle:
                    await self.cancel_navigation()
                    await asyncio.sleep(0.5)
                asyncio.create_task(self.do_patrol(waypoints, task_id))

        elif msg_type == "start_waypoint_nav":
            waypoints = data.get("waypoints", [])
            task_id = data.get("task_id")
            if len(waypoints) >= 1:
                await self.cancel_navigation()
                await asyncio.sleep(0.3)
                asyncio.create_task(self.do_follow_waypoints(waypoints, task_id))

        elif msg_type == "cancel_nav":
            await self.cancel_navigation()

        elif msg_type == "set_initial_pose":
            x = data.get("x", 0)
            y = data.get("y", 0)
            theta = data.get("theta", 0)
            self.publish_initial_pose(x, y, theta)

        elif msg_type == "switch_map":
            map_file = data.get("map_file", "")
            if map_file:
                asyncio.create_task(self._switch_map(map_file))

    async def _switch_map(self, map_file):
        """通过 map_server LoadMap 服务切换地图"""
        from nav2_msgs.srv import LoadMap

        self.get_logger().info(f"收到切换地图指令: {map_file}")

        # 构造绝对路径
        if not map_file.startswith("/"):
            bridge_dir = os.path.dirname(os.path.abspath(__file__))
            map_file = os.path.join(bridge_dir, map_file)

        if not hasattr(self, '_load_map_client'):
            self._load_map_client = self.create_client(LoadMap, '/map_server/load_map')

        if not self._load_map_client.wait_for_service(timeout_sec=5.0):
            self.get_logger().error("map_server/load_map 服务不可用")
            await self._ws_send({
                "type": "switch_map_result",
                "data": {"ok": False, "error": "map_server service unavailable"}
            })
            return

        req = LoadMap.Request()
        req.map_url = map_file
        self.get_logger().info(f"调用 LoadMap: {map_file}")

        future = self._load_map_client.call_async(req)

        # 轮询等待结果（不能用 spin_until_future_complete，会和后台 spin 线程死锁）
        for _ in range(100):  # 最多等10秒
            if future.done():
                break
            await asyncio.sleep(0.1)

        if not future.done():
            self.get_logger().error("LoadMap 服务调用超时")
            await self._ws_send({
                "type": "switch_map_result",
                "data": {"ok": False, "error": "LoadMap timeout"}
            })
            return

        resp = future.result()
        if resp is not None and resp.result == 0:
            self.get_logger().info("地图切换成功!")

            # 更新当前地图跟踪
            self._current_map = map_file
            self._map_detected = True

            await self._ws_send({
                "type": "switch_map_result",
                "data": {"ok": True, "map_file": map_file}
            })

            # 切换地图后触发全局重定位
            try:
                from std_srvs.srv import Empty
                if not hasattr(self, '_global_loc_client'):
                    self._global_loc_client = self.create_client(Empty, '/reinitialize_global_localization')
                if self._global_loc_client.wait_for_service(timeout_sec=3.0):
                    self._global_loc_client.call_async(Empty.Request())
                    self.get_logger().info("已触发全局重定位")
            except Exception as e:
                self.get_logger().warn(f"触发重定位失败: {e}")
        else:
            self.get_logger().error("地图切换失败")
            await self._ws_send({
                "type": "switch_map_result",
                "data": {"ok": False, "error": "LoadMap failed"}
            })

    async def ws_main(self):
        """WebSocket 主循环, 自动重连"""
        self._loop = asyncio.get_event_loop()

        while True:
            try:
                async with websockets.connect(CLOUD_WS_URL) as ws:
                    self.get_logger().info(f"WebSocket 已连接: {CLOUD_WS_URL}")
                    self._ws = ws
                    # 连接后立即上报 Nav2 就绪状态
                    await self._ws_send({
                        "type": "nav_ready",
                        "data": {
                            "ready": self.check_nav2_ready(),
                            "tf_ready": self._tf_ready,
                        }
                    })
                    # 启动状态上报
                    status_task = asyncio.create_task(self._status_loop())
                    try:
                        async for raw in ws:
                            await self._handle_message(raw)
                    finally:
                        status_task.cancel()
                        self._ws = None
            except (websockets.ConnectionClosed, ConnectionRefusedError, OSError) as e:
                self.get_logger().warn(f"WebSocket 断开: {e}, {RECONNECT_DELAY}s 后重连")
            except Exception as e:
                self.get_logger().error(f"WebSocket 异常: {e}, {RECONNECT_DELAY}s 后重连")
            await asyncio.sleep(RECONNECT_DELAY)


def main():
    rclpy.init()
    node = CloudNavBridge()

    # ROS2 spin 在后台线程
    spin_thread = threading.Thread(target=rclpy.spin, args=(node,), daemon=True)
    spin_thread.start()

    # WebSocket 在主线程 asyncio
    try:
        asyncio.run(node.ws_main())
    except KeyboardInterrupt:
        node.get_logger().info("收到中断信号, 退出")
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()

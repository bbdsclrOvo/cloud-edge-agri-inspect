#!/usr/bin/env python3
"""
AMCL 全局自动定位节点 - 无需手动标定起始位置

原理:
  1. 调用 /reinitialize_global_localization 将粒子散布全地图
  2. 控制小车原地旋转，让激光雷达扫描环境特征
  3. 监测 AMCL 协方差，收敛后停止旋转
  4. 超时保护

用法:
  export ROS_DOMAIN_ID=30
  source /opt/ros/humble/setup.bash
  python3 auto_localize.py
"""
import sys
import time
import math

import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
from geometry_msgs.msg import Twist, PoseWithCovarianceStamped
from std_srvs.srv import Empty


# 可调参数
SPIN_VEL = 0.5          # 旋转角速度 (rad/s)，正值=逆时针
COV_THRESHOLD_XY = 0.15  # xy协方差收敛阈值
COV_THRESHOLD_YAW = 0.2  # yaw协方差收敛阈值
TIMEOUT = 35.0           # 最大等待时间(秒)
CHECK_INTERVAL = 0.5     # 协方差检查间隔(秒)
STABLE_COUNT = 3         # 连续N次低于阈值才算收敛


class AutoLocalizer(Node):
    def __init__(self):
        super().__init__("auto_localizer")
        self.get_logger().info("自动定位节点启动")

        # 速度发布器
        self.cmd_vel_pub = self.create_publisher(Twist, "/cmd_vel", 10)

        # AMCL 位姿订阅
        amcl_qos = QoSProfile(
            reliability=ReliabilityPolicy.RELIABLE,
            durability=DurabilityPolicy.VOLATILE,
            depth=5
        )
        self.amcl_sub = self.create_subscription(
            PoseWithCovarianceStamped, "/amcl_pose",
            self._amcl_cb, amcl_qos
        )

        # 全局定位服务客户端
        self.global_loc_client = self.create_client(Empty, "/reinitialize_global_localization")

        # 状态
        self._cov_x = float('inf')
        self._cov_y = float('inf')
        self._cov_yaw = float('inf')
        self._pose_x = 0.0
        self._pose_y = 0.0
        self._pose_yaw = 0.0
        self._got_amcl = False

    def _amcl_cb(self, msg):
        """AMCL 位姿回调"""
        cov = msg.pose.covariance
        self._cov_x = cov[0]
        self._cov_y = cov[7]
        self._cov_yaw = cov[35]

        pos = msg.pose.pose.position
        ori = msg.pose.pose.orientation
        self._pose_x = pos.x
        self._pose_y = pos.y
        # yaw from quaternion
        siny = 2.0 * (ori.w * ori.z + ori.x * ori.y)
        cosy = 1.0 - 2.0 * (ori.y * ori.y + ori.z * ori.z)
        self._pose_yaw = math.atan2(siny, cosy)

        self._got_amcl = True

    def send_spin(self, angular_z):
        """发送旋转命令"""
        twist = Twist()
        twist.angular.z = float(angular_z)
        self.cmd_vel_pub.publish(twist)

    def stop(self):
        """停止运动"""
        twist = Twist()
        self.cmd_vel_pub.publish(twist)

    def is_converged(self):
        """检查AMCL是否收敛"""
        return (
            self._cov_x < COV_THRESHOLD_XY and
            self._cov_y < COV_THRESHOLD_XY and
            self._cov_yaw < COV_THRESHOLD_YAW
        )

    def run(self):
        """执行自动定位"""
        # Step 1: 等待全局定位服务
        self.get_logger().info("等待 global_localization 服务...")
        if not self.global_loc_client.wait_for_service(timeout_sec=10.0):
            self.get_logger().error("global_localization 服务不可用!")
            self.get_logger().error("请确认 AMCL 已启动")
            return False

        # Step 2: 调用全局定位（粒子散布全地图）
        self.get_logger().info("调用全局定位 → 粒子散布全地图")
        future = self.global_loc_client.call_async(Empty.Request())
        rclpy.spin_until_future_complete(self, future, timeout_sec=5.0)
        if future.result() is not None:
            self.get_logger().info("全局定位已触发")
        else:
            self.get_logger().warn("全局定位调用超时，继续尝试...")

        # Step 3: 小车原地旋转 + 监测收敛
        self.get_logger().info(f"开始原地旋转 (角速度={SPIN_VEL} rad/s)")
        self.get_logger().info(f"收敛阈值: xy<{COV_THRESHOLD_XY}, yaw<{COV_THRESHOLD_YAW}")

        start_time = time.time()
        stable_count = 0
        direction = 1  # 1=逆时针, -1=顺时针，每隔一段时间换向

        while True:
            elapsed = time.time() - start_time

            # 超时检查
            if elapsed > TIMEOUT:
                self.stop()
                self.get_logger().warn(f"超时 ({TIMEOUT}s)! 未能收敛")
                if self._got_amcl:
                    self.get_logger().warn(
                        f"当前协方差: x={self._cov_x:.4f}, y={self._cov_y:.4f}, yaw={self._cov_yaw:.4f}"
                    )
                    self.get_logger().info(
                        f"当前位姿估计: ({self._pose_x:.2f}, {self._pose_y:.2f}, {math.degrees(self._pose_yaw):.1f}°)"
                    )
                return False

            # 每5秒换一次旋转方向，增加观测多样性
            if int(elapsed) % 10 >= 5:
                direction = -1
            else:
                direction = 1

            # 旋转
            self.send_spin(SPIN_VEL * direction)

            # 处理ROS回调
            rclpy.spin_once(self, timeout_sec=CHECK_INTERVAL)

            # 检查收敛
            if self._got_amcl:
                if self.is_converged():
                    stable_count += 1
                    if stable_count >= STABLE_COUNT:
                        self.stop()
                        self.get_logger().info("=" * 50)
                        self.get_logger().info("定位收敛成功!")
                        self.get_logger().info(
                            f"  位姿: ({self._pose_x:.3f}, {self._pose_y:.3f}, "
                            f"{math.degrees(self._pose_yaw):.1f}°)"
                        )
                        self.get_logger().info(
                            f"  协方差: x={self._cov_x:.4f}, y={self._cov_y:.4f}, "
                            f"yaw={self._cov_yaw:.4f}"
                        )
                        self.get_logger().info(f"  耗时: {elapsed:.1f}s")
                        self.get_logger().info("=" * 50)
                        return True
                else:
                    stable_count = 0

                # 定期打印状态
                if int(elapsed * 2) % 4 == 0:
                    self.get_logger().info(
                        f"  [{elapsed:.0f}s] cov: x={self._cov_x:.4f} y={self._cov_y:.4f} "
                        f"yaw={self._cov_yaw:.4f} "
                        f"{'>> 收敛中' if stable_count > 0 else ''}"
                    )


def main():
    rclpy.init()
    node = AutoLocalizer()

    try:
        success = node.run()
    except KeyboardInterrupt:
        node.stop()
        node.get_logger().info("用户中断")
        success = False
    finally:
        node.stop()
        node.destroy_node()
        rclpy.shutdown()

    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()

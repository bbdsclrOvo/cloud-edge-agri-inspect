"""Check odom_raw timestamp vs system time"""
import rclpy
from nav_msgs.msg import Odometry
import time as t

rclpy.init()
node = rclpy.create_node("test_stamp")
got = [False]

def cb(msg):
    if not got[0]:
        got[0] = True
        ros_t = msg.header.stamp.sec + msg.header.stamp.nanosec / 1e9
        sys_t = t.time()
        print(f"odom_raw stamp: {ros_t:.3f}")
        print(f"system time:    {sys_t:.3f}")
        print(f"diff:           {sys_t - ros_t:.3f} seconds")

node.create_subscription(Odometry, "/odom_raw", cb, 10)
for _ in range(50):
    rclpy.spin_once(node, timeout_sec=0.1)
    if got[0]:
        break
if not got[0]:
    print("no odom_raw received")
node.destroy_node()
rclpy.shutdown()

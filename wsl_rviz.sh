#!/bin/bash
# ============================================================
#  WSL2 RViz2 可视化 - 连接小车查看建图/导航
#
#  用法:
#    ./wsl_rviz.sh slam      # 查看SLAM建图
#    ./wsl_rviz.sh nav       # 查看导航(可发目标点)
#    ./wsl_rviz.sh topic     # 只查看当前话题列表
# ============================================================

export ROS_DOMAIN_ID=30
source /opt/ros/humble/setup.bash

# Fix: WSLg D3D12 GPU causes RViz2 segfault, force software rendering
export LIBGL_ALWAYS_SOFTWARE=1

MODE="${1:-slam}"

echo "============================================"
echo "  WSL2 RViz2 Viewer"
echo "============================================"
echo "  ROS_DOMAIN_ID: $ROS_DOMAIN_ID"
echo "  Mode: $MODE"
echo "============================================"
echo ""

case $MODE in
    slam)
        echo "[SLAM] Starting RViz2 for mapping..."
        echo "  Make sure Jetson is running SLAM node"
        echo ""
        rviz2 -d /home/bbds/rviz_config/nav2.rviz 2>/dev/null \
            || rviz2
        ;;
    nav)
        echo "[NAV] Starting RViz2 for navigation..."
        echo "  Use '2D Pose Estimate' to set initial pose"
        echo "  Use '2D Goal Pose' to send navigation target"
        echo ""
        rviz2 -d /home/bbds/rviz_config/nav2.rviz 2>/dev/null \
            || rviz2
        ;;
    topic)
        echo "[TOPICS] Available ROS2 topics:"
        ros2 topic list
        ;;
    *)
        echo "Unknown mode: $MODE"
        echo "Usage: $0 [slam|nav|topic]"
        exit 1
        ;;
esac

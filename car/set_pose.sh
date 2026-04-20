#!/bin/bash
# ============================================================
#  Quick AMCL initial pose setter
#  Usage: ./set_pose.sh X Y THETA
#  Example: ./set_pose.sh 0 0 0        (origin, facing +x)
#           ./set_pose.sh 1.5 2.0 1.57 (x=1.5, y=2.0, 90deg)
# ============================================================

X=${1:-0}; Y=${2:-0}; THETA=${3:-0}

export ROS_DOMAIN_ID=30
source /opt/ros/humble/setup.bash

Z=$(python3 -c "import math; print(math.sin($THETA/2))")
W=$(python3 -c "import math; print(math.cos($THETA/2))")

echo "[SET_POSE] Publishing initial pose: x=$X, y=$Y, theta=$THETA (z=$Z, w=$W)"

ros2 topic pub --once /initialpose geometry_msgs/msg/PoseWithCovarianceStamped \
  "{header: {frame_id: 'map'}, pose: {pose: {position: {x: $X, y: $Y, z: 0.0}, orientation: {x: 0.0, y: 0.0, z: $Z, w: $W}}, covariance: [0.25,0,0,0,0,0, 0,0.25,0,0,0,0, 0,0,0,0,0,0, 0,0,0,0,0,0, 0,0,0,0,0,0, 0,0,0,0,0,0.07]}}"

echo "[OK] Initial pose set to ($X, $Y, $THETA)"
echo ""
echo "Tip: If the laser still doesn't align, try adjusting x/y/theta"
echo "     or use RViz '2D Pose Estimate' for precise placement."

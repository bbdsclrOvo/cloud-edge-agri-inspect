#!/bin/bash
# ============================================================
#  智能等待 + 初始化脚本
#  替代原来分散的 lifecycle/init_pose 窗口
#  用轮询代替固定 sleep，大幅缩短启动时间
#
#  用法: ./wait_and_init.sh [--auto-loc] [--init-pose x,y,theta]
# ============================================================

export ROS_DOMAIN_ID=30
source /opt/ros/humble/setup.bash
[ -f "$HOME/yahboomcar_ws/install/setup.bash" ] && source "$HOME/yahboomcar_ws/install/setup.bash"
[ -f "$HOME/M3Pro_ws/install/setup.bash" ] && source "$HOME/M3Pro_ws/install/setup.bash"
[ -f "$HOME/Desktop/laser_slam_nav/install/setup.bash" ] && source "$HOME/Desktop/laser_slam_nav/install/setup.bash"

BRIDGE_DIR="$(cd "$(dirname "$0")" && pwd)"
AUTO_LOC=false
INIT_POSE=""
MAX_WAIT=60  # 最长等待秒数

while [[ $# -gt 0 ]]; do
    case $1 in
        --auto-loc)  AUTO_LOC=true; shift ;;
        --init-pose) INIT_POSE="$2"; shift 2 ;;
        *) shift ;;
    esac
done

echo "============================================"
echo "  智能等待 + 初始化"
echo "============================================"
echo "  auto-loc:   $AUTO_LOC"
echo "  init-pose:  ${INIT_POSE:-not set}"
echo "============================================"
echo ""

# ── Phase 1: 等待 Nav2 节点启动 ──
echo "[Phase 1] 等待 Nav2 节点启动..."
WAIT_START=$(date +%s)

# 先等最少10秒让launch文件加载
sleep 8

for i in $(seq 1 $MAX_WAIT); do
    STATE=$(ros2 lifecycle get /map_server 2>/dev/null)
    if echo "$STATE" | grep -qE '(inactive|active)'; then
        echo "  map_server 已启动: $STATE"
        break
    fi
    ELAPSED=$(( $(date +%s) - WAIT_START ))
    if [ $ELAPSED -ge $MAX_WAIT ]; then
        echo "  [TIMEOUT] 等待 $MAX_WAIT 秒，map_server 未启动"
        echo "  请检查 Nav2 launch 是否有错误"
        exit 1
    fi
    echo "  等待中... (${ELAPSED}s)"
    sleep 2
done

# ── Phase 2: 激活 Lifecycle 节点 ──
echo ""
echo "[Phase 2] 检查并激活 Lifecycle 节点..."

for attempt in 1 2 3; do
    STATE=$(ros2 lifecycle get /map_server 2>/dev/null)
    if echo "$STATE" | grep -q 'active \[3\]'; then
        echo "  map_server 已激活!"
        break
    fi

    echo "  [尝试 $attempt/3] map_server 状态: $STATE → 激活中..."
    ros2 lifecycle set /map_server activate 2>/dev/null
    sleep 2
    ros2 lifecycle set /amcl activate 2>/dev/null
    sleep 3

    STATE=$(ros2 lifecycle get /map_server 2>/dev/null)
    if echo "$STATE" | grep -q 'active \[3\]'; then
        echo "  激活成功!"
        break
    fi
done

# 验证 AMCL 也已激活
AMCL_STATE=$(ros2 lifecycle get /amcl 2>/dev/null)
echo "  amcl 状态: $AMCL_STATE"

# ── Phase 3: 初始位姿 / 自动定位 ──
echo ""
if [ "$AUTO_LOC" = true ]; then
    echo "[Phase 3] AMCL 全局定位..."
    # 等待2秒确保AMCL完全就绪
    sleep 2
    python3 "$BRIDGE_DIR/auto_localize.py"
elif [ -n "$INIT_POSE" ]; then
    echo "[Phase 3] 发布初始位姿: $INIT_POSE"
    sleep 2
    IFS=',' read -r INIT_X INIT_Y INIT_THETA <<< "$INIT_POSE"
    INIT_X=${INIT_X:-0}; INIT_Y=${INIT_Y:-0}; INIT_THETA=${INIT_THETA:-0}

    Z=$(python3 -c "import math; print(math.sin($INIT_THETA/2))")
    W=$(python3 -c "import math; print(math.cos($INIT_THETA/2))")

    ros2 topic pub --once /initialpose geometry_msgs/msg/PoseWithCovarianceStamped \
        "{header: {frame_id: 'map'}, pose: {pose: {position: {x: $INIT_X, y: $INIT_Y}, orientation: {z: $Z, w: $W}}, covariance: [0.25,0,0,0,0,0, 0,0.25,0,0,0,0, 0,0,0,0,0,0, 0,0,0,0,0,0, 0,0,0,0,0,0, 0,0,0,0,0,0.07]}}"

    echo "  初始位姿已发布: ($INIT_X, $INIT_Y, $INIT_THETA)"
else
    echo "[Phase 3] 跳过（未指定 --auto-loc 或 --init-pose）"
    echo "  提示: 请在 RViz2 中手动设置初始位姿"
fi

TOTAL_TIME=$(( $(date +%s) - WAIT_START ))
echo ""
echo "============================================"
echo "  初始化完成! (耗时 ${TOTAL_TIME}s)"
echo "============================================"

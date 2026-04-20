#!/bin/bash
# ============================================================
#  Nav2 Diagnostic Tool
#  Run this after starting nav mode to check for common issues
#  Usage: ./diagnose_nav.sh
#         ./diagnose_nav.sh --fix   (auto-fix lifecycle issues)
# ============================================================

AUTO_FIX=false
[ "$1" = "--fix" ] && AUTO_FIX=true

export ROS_DOMAIN_ID=30
source /opt/ros/humble/setup.bash

echo "============================================"
echo "  Nav2 Diagnostic Report"
echo "============================================"
echo ""

PASS=0; FAIL=0

check() {
    if [ $1 -eq 0 ]; then
        echo "  [OK] $2"
        PASS=$((PASS+1))
    else
        echo "  [!!] $2"
        FAIL=$((FAIL+1))
    fi
}

# ── 1. Key nodes ──
echo "[1/7] Checking key nodes..."
for node in amcl map_server controller_server planner_server bt_navigator time_relay; do
    ros2 node list 2>/dev/null | grep -q "$node"
    check $? "$node running"
done

echo ""

# ── 2. Lifecycle state (NEW) ──
echo "[2/7] Checking lifecycle state..."
for node in map_server amcl; do
    STATE=$(ros2 lifecycle get /$node 2>/dev/null)
    if echo "$STATE" | grep -q "active \[3\]"; then
        check 0 "$node lifecycle: active"
    else
        check 1 "$node lifecycle: $STATE (should be active!)"
        if $AUTO_FIX; then
            echo "        -> Auto-fixing: activating $node..."
            ros2 lifecycle set /$node activate 2>/dev/null
            sleep 1
            NEW_STATE=$(ros2 lifecycle get /$node 2>/dev/null)
            echo "        -> New state: $NEW_STATE"
        else
            echo "        -> Fix: ros2 lifecycle set /$node activate"
            echo "        -> Or run: ./diagnose_nav.sh --fix"
        fi
    fi
done

echo ""

# ── 3. Map topic ──
echo "[3/7] Checking /map topic (3s timeout)..."
timeout 3 ros2 topic echo /map --once > /dev/null 2>&1
check $? "/map has data (map loaded)"

echo ""

# ── 4. TF: map -> odom ──
echo "[4/7] Checking TF map->odom (3s timeout)..."
timeout 3 ros2 run tf2_ros tf2_echo map odom --count 1 > /dev/null 2>&1
RET=$?
check $RET "map->odom TF exists (AMCL publishing)"
if [ $RET -ne 0 ]; then
    echo "        -> AMCL may not be localized. Try: ./set_pose.sh 0 0 0"
fi

echo ""

# ── 5. TF: odom -> base_footprint ──
echo "[5/7] Checking TF odom->base_footprint (3s timeout)..."
timeout 3 ros2 run tf2_ros tf2_echo odom base_footprint --count 1 > /dev/null 2>&1
RET=$?
check $RET "odom->base_footprint TF exists (odometry ok)"
if [ $RET -ne 0 ]; then
    echo "        -> Odometry chain broken. Check EKF / robot_state_publisher."
fi

echo ""

# ── 6. AMCL pose output ──
echo "[6/7] Checking /amcl_pose (3s timeout)..."
AMCL_OUT=$(timeout 3 ros2 topic echo /amcl_pose --once 2>/dev/null)
if [ -n "$AMCL_OUT" ]; then
    check 0 "/amcl_pose has data"
    PX=$(echo "$AMCL_OUT" | grep -A3 "position:" | grep "x:" | head -1 | awk '{print $2}')
    PY=$(echo "$AMCL_OUT" | grep -A3 "position:" | grep "y:" | head -1 | awk '{print $2}')
    echo "        -> AMCL pose: x=$PX, y=$PY"
else
    check 1 "/amcl_pose has data"
    echo "        -> AMCL not publishing. Set initial pose first!"
fi

echo ""

# ── 7. Available maps ──
echo "[7/7] Available maps:"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ls "$SCRIPT_DIR/maps/"*.yaml 2>/dev/null | while read f; do
    echo "  maps/$(basename "$f")"
done
if [ -z "$(ls "$SCRIPT_DIR/maps/"*.yaml 2>/dev/null)" ]; then
    echo "  (none)"
fi

echo ""
echo "============================================"
echo "  Result: $PASS passed, $FAIL failed"
echo "============================================"

if [ $FAIL -gt 0 ]; then
    echo ""
    echo "  Quick fixes:"
    echo "  1. Lifecycle stuck -> ./diagnose_nav.sh --fix"
    echo "  2. No map          -> Check --map path"
    echo "  3. No map->odom    -> ./set_pose.sh 0 0 0"
    echo "  4. No odom         -> Wait 30s for system init, check EKF"
    echo "  5. Laser drift     -> Set initial pose near actual position"
    echo ""
fi

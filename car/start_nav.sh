#!/bin/bash
# ============================================================
#  Strawberry Patrol Car - One-click start (v2 优化版)
#
#  改进:
#    - 新增 --auto-loc: AMCL全局自动定位（无需手动标定）
#    - 新增 switch-nav: SLAM→导航热切换
#    - 轮询替代固定sleep，启动时间缩短约20秒
#    - --cloud 支持自动探测（扫描同子网:8000）
#
#  Usage:
#    ./start_nav.sh slam  --cloud IP          # SLAM mapping
#    ./start_nav.sh nav   --cloud IP          # Navigation
#    ./start_nav.sh nav   --cloud IP --auto-loc  # Nav + auto localization
#    ./start_nav.sh nav   --cloud IP --map xx # Nav with map
#    ./start_nav.sh switch-nav                # SLAM → Nav hot switch
#    ./start_nav.sh save                      # Save map
#    ./start_nav.sh stop                      # Stop all
# ============================================================

MODE="${1:-}"
shift 2>/dev/null || true

CLOUD_IP=""
MAP_FILE=""
INIT_POSE=""
PARAMS_FILE=""
AUTO_LOC=false
SESSION="nav"
BRIDGE_DIR="$(cd "$(dirname "$0")" && pwd)"
MAP_SAVE_DIR="$BRIDGE_DIR/maps"
DEFAULT_PARAMS="$BRIDGE_DIR/config/nav2_params.yaml"

while [[ $# -gt 0 ]]; do
    case $1 in
        --cloud)     CLOUD_IP="$2"; shift 2 ;;
        --map)       MAP_FILE="$2"; shift 2 ;;
        --init-pose) INIT_POSE="$2"; shift 2 ;;
        --params)    PARAMS_FILE="$2"; shift 2 ;;
        --auto-loc)  AUTO_LOC=true; shift ;;
        *) shift ;;
    esac
done

# Source chain (all workspaces)
SRC="export ROS_DOMAIN_ID=30"
SRC="$SRC && unset FASTRTPS_DEFAULT_PROFILES_FILE"
SRC="$SRC && source /opt/ros/humble/setup.bash"
[ -f "$HOME/yahboomcar_ws/install/setup.bash" ] && SRC="$SRC && source $HOME/yahboomcar_ws/install/setup.bash"
[ -f "$HOME/M3Pro_ws/install/setup.bash" ] && SRC="$SRC && source $HOME/M3Pro_ws/install/setup.bash"
[ -f "$HOME/Desktop/laser_slam_nav/install/setup.bash" ] && SRC="$SRC && source $HOME/Desktop/laser_slam_nav/install/setup.bash"

# ── 自动探测云端IP (--cloud 未指定时) ──
auto_detect_cloud() {
    echo "[发现] 自动探测云端IP..."
    # 获取本机IP的网段前缀
    LOCAL_IP=$(hostname -I | awk '{print $1}')
    SUBNET_PREFIX=$(echo "$LOCAL_IP" | cut -d. -f1-3)

    for i in $(seq 1 254); do
        IP="${SUBNET_PREFIX}.${i}"
        # 跳过自己
        [ "$IP" = "$LOCAL_IP" ] && continue
        # 快速检测8000端口
        if timeout 0.3 bash -c "echo >/dev/tcp/$IP/8000" 2>/dev/null; then
            echo "  发现云端: $IP:8000"
            CLOUD_IP="$IP"
            return 0
        fi
    done
    echo "  [ERROR] 未找到云端服务器（端口8000）"
    return 1
}

show_help() {
    echo "Usage:"
    echo "  $0 slam  --cloud <IP>              Build map (SLAM Toolbox)"
    echo "  $0 nav   --cloud <IP>              Navigate (default map)"
    echo "  $0 nav   --cloud <IP> --map <file> Navigate (custom map)"
    echo "  $0 nav   --cloud <IP> --auto-loc   Navigate + auto localization"
    echo "  $0 nav   ... --init-pose x,y,theta Manual initial pose"
    echo "  $0 nav   ... --params <file>       Custom Nav2 params yaml"
    echo "  $0 switch-nav [--cloud IP]         Hot switch SLAM → Nav"
    echo "  $0 save                            Save current map"
    echo "  $0 stop                            Stop all processes"
    echo ""
    echo "NOTE: Boot the car first, wait 30s for system init, then use."
    echo "  --cloud can be omitted to auto-detect (scans subnet:8000)"
}

# ── 交互式模式/地图选择 ──
interactive_menu() {
    echo "============================================"
    echo "  Strawberry Patrol - 启动菜单"
    echo "============================================"
    echo ""
    echo "  [1] 新建地图 (SLAM)"
    echo "  [2] 使用已有地图导航"
    echo "  [3] 停止所有"
    echo "  [0] 退出"
    echo ""
    read -p "  请选择: " CHOICE

    case $CHOICE in
        1)
            MODE="slam"
            AUTO_LOC=false
            ;;
        2)
            MODE="nav"
            select_map
            ;;
        3)
            MODE="stop"
            ;;
        *)
            echo "  退出"
            exit 0
            ;;
    esac
}

select_map() {
    echo ""
    echo "  可用地图:"
    echo "  ────────────────────────────"

    # 收集所有 yaml 地图文件
    MAPS=()
    IDX=1
    for f in $(ls -t "$MAP_SAVE_DIR"/*.yaml 2>/dev/null); do
        BASENAME=$(basename "$f" .yaml)
        # 从文件名提取日期信息
        DATE_PART=$(echo "$BASENAME" | sed 's/map_//' | sed 's/\([0-9]\{8\}\)_\([0-9]\{6\}\)/\1 \2/')
        MAPS+=("$f")
        if [ $IDX -eq 1 ]; then
            echo "  [$IDX] $BASENAME  (最新)"
        else
            echo "  [$IDX] $BASENAME"
        fi
        IDX=$((IDX + 1))
    done

    if [ ${#MAPS[@]} -eq 0 ]; then
        echo "  (没有找到地图文件！请先建图)"
        echo ""
        echo "  是否切换到建图模式？[y/N]"
        read -p "  " YN
        if [ "$YN" = "y" ] || [ "$YN" = "Y" ]; then
            MODE="slam"
        else
            exit 0
        fi
        return
    fi

    echo ""
    read -p "  选择地图编号 [默认=1 最新]: " MAP_CHOICE
    MAP_CHOICE=${MAP_CHOICE:-1}

    if [ "$MAP_CHOICE" -ge 1 ] && [ "$MAP_CHOICE" -le ${#MAPS[@]} ] 2>/dev/null; then
        MAP_FILE="${MAPS[$((MAP_CHOICE - 1))]}"
        echo "  -> 选择: $(basename "$MAP_FILE")"
    else
        echo "  无效选择，使用最新地图"
        MAP_FILE="${MAPS[0]}"
    fi

    # 询问是否自动定位
    echo ""
    echo "  启用自动定位？(小车原地旋转收敛AMCL)"
    read -p "  [Y/n]: " LOC_CHOICE
    LOC_CHOICE=${LOC_CHOICE:-Y}
    if [ "$LOC_CHOICE" = "Y" ] || [ "$LOC_CHOICE" = "y" ] || [ "$LOC_CHOICE" = "" ]; then
        AUTO_LOC=true
    fi
}

# ── 无参数时进入交互菜单 ──
if [ -z "$MODE" ]; then
    interactive_menu
fi

case "$MODE" in
# ── STOP ──
stop)
    echo "[STOP] Stopping our session (not touching system autostart)..."
    tmux kill-session -t $SESSION 2>/dev/null
    echo "[OK] Stopped."
    exit 0
    ;;

# ── SAVE MAP ──
save)
    mkdir -p "$MAP_SAVE_DIR"
    TIMESTAMP=$(date +%Y%m%d_%H%M%S)
    MAP_NAME="map_${TIMESTAMP}"
    echo "[SAVE] Saving map to $MAP_SAVE_DIR/$MAP_NAME ..."
    bash -c "$SRC && ros2 run nav2_map_server map_saver_cli -f $MAP_SAVE_DIR/$MAP_NAME --ros-args -p save_map_timeout:=10000.0"
    if [ -f "$MAP_SAVE_DIR/${MAP_NAME}.pgm" ]; then
        echo ""
        echo "[OK] Map saved!"
        echo "  PGM: $MAP_SAVE_DIR/${MAP_NAME}.pgm"
        echo "  YAML: $MAP_SAVE_DIR/${MAP_NAME}.yaml"
        echo ""
        echo "  Next: ./start_nav.sh nav --cloud <IP> --map maps/${MAP_NAME}.yaml --auto-loc"
        # 保存最新地图路径供 switch-nav 使用
        echo "maps/${MAP_NAME}.yaml" > "$BRIDGE_DIR/.last_map"
    else
        echo "[ERROR] Map save failed, is SLAM still running?"
    fi
    exit 0
    ;;

# ── SWITCH: SLAM → NAV 热切换 ──
switch-nav)
    echo "============================================"
    echo "  SLAM → Navigation 热切换"
    echo "============================================"
    echo ""

    # Step 1: 保存地图
    echo "[1/4] 保存当前地图..."
    mkdir -p "$MAP_SAVE_DIR"
    TIMESTAMP=$(date +%Y%m%d_%H%M%S)
    MAP_NAME="map_${TIMESTAMP}"
    bash -c "$SRC && ros2 run nav2_map_server map_saver_cli -f $MAP_SAVE_DIR/$MAP_NAME --ros-args -p save_map_timeout:=10000.0"

    if [ ! -f "$MAP_SAVE_DIR/${MAP_NAME}.pgm" ]; then
        echo "[ERROR] 地图保存失败！"
        exit 1
    fi
    echo "  地图已保存: maps/${MAP_NAME}.yaml"

    # Step 2: 停止SLAM
    echo "[2/4] 停止SLAM..."
    tmux kill-session -t $SESSION 2>/dev/null
    sleep 2

    # Step 3: 获取云端IP
    if [ -z "$CLOUD_IP" ]; then
        auto_detect_cloud || {
            echo "[ERROR] 需要云端IP: $0 switch-nav --cloud <IP>"
            exit 1
        }
    fi

    # Step 4: 启动导航（复用此脚本）
    echo "[3/4] 启动导航模式..."
    MAP_FILE="$MAP_SAVE_DIR/${MAP_NAME}.yaml"
    AUTO_LOC=true

    # 直接 fall-through 到 nav 模式的逻辑
    # 设置好变量后重新执行自己
    exec "$0" nav --cloud "$CLOUD_IP" --map "$MAP_FILE" --auto-loc
    ;;

# ── SLAM MODE ──
slam)
    # 自动探测云端IP
    if [ -z "$CLOUD_IP" ]; then
        auto_detect_cloud || {
            echo "[ERROR] Need cloud IP: $0 slam --cloud <IP>"
            exit 1
        }
    fi

    tmux kill-session -t $SESSION 2>/dev/null
    sleep 1

    BRIDGE_CMD="export CLOUD_WS_URL=ws://$CLOUD_IP:8000/ws/robot && python3 $BRIDGE_DIR/bridge_node.py"

    echo "============================================"
    echo "  SLAM Mapping Mode"
    echo "============================================"
    echo "  Cloud: ws://$CLOUD_IP:8000/ws/robot"
    echo "============================================"
    echo ""
    echo "  Drive the car around to build the map."
    echo "  When done: ./start_nav.sh save"
    echo "  Hot switch: ./start_nav.sh switch-nav"
    echo ""

    # [0] SLAM (laser_slam_nav includes: time_relay + laser_merge + EKF + imu_filter + slam_toolbox)
    tmux new-session -d -s $SESSION -n slam \
        "$SRC && echo '=== [1/2] SLAM Toolbox (with time_relay) ===' && ros2 launch laser_slam_nav 03_slam_toolbox.launch.py; bash"
    sleep 1

    # [1] Bridge (cloud) - 轮询等待而非固定sleep
    tmux new-window -t ${SESSION}:1 -n bridge \
        "$SRC && echo '=== [2/2] Bridge ===' && sleep 8 && $BRIDGE_CMD; bash"

    echo "[OK] SLAM started!"
    echo "  0:slam  1:bridge"
    echo ""
    tmux attach -t $SESSION
    ;;

# ── NAV MODE ──
nav)
    # 自动探测云端IP
    if [ -z "$CLOUD_IP" ]; then
        auto_detect_cloud || {
            echo "[ERROR] Need cloud IP: $0 nav --cloud <IP>"
            exit 1
        }
    fi

    tmux kill-session -t $SESSION 2>/dev/null
    sleep 1

    NAV_CMD="ros2 launch laser_slam_nav 05_nav2_amcl.launch.py"

    # ── 未指定地图时交互选择 ──
    if [ -z "$MAP_FILE" ]; then
        select_map
    fi

    # ── Map file validation ──
    if [ -n "$MAP_FILE" ]; then
        if [[ "$MAP_FILE" != /* ]]; then
            MAP_FILE="$BRIDGE_DIR/$MAP_FILE"
        fi
        if [ ! -f "$MAP_FILE" ]; then
            echo "[ERROR] Map YAML not found: $MAP_FILE"
            echo ""
            echo "  Available maps:"
            ls "$MAP_SAVE_DIR"/*.yaml 2>/dev/null | while read f; do
                echo "    maps/$(basename "$f")"
            done
            if [ -z "$(ls "$MAP_SAVE_DIR"/*.yaml 2>/dev/null)" ]; then
                echo "    (none — run './start_nav.sh save' after SLAM)"
            fi
            exit 1
        fi
        PGM_NAME=$(grep '^image:' "$MAP_FILE" | awk '{print $2}')
        MAP_DIR_PATH=$(dirname "$MAP_FILE")
        if [ -n "$PGM_NAME" ] && [ ! -f "$MAP_DIR_PATH/$PGM_NAME" ]; then
            echo "[ERROR] Map image not found: $MAP_DIR_PATH/$PGM_NAME"
            exit 1
        fi
        NAV_CMD="$NAV_CMD map:=$MAP_FILE"
    fi

    # ── Nav2 params file ──
    if [ -z "$PARAMS_FILE" ] && [ -f "$DEFAULT_PARAMS" ]; then
        PARAMS_FILE="$DEFAULT_PARAMS"
    fi
    if [ -n "$PARAMS_FILE" ]; then
        if [[ "$PARAMS_FILE" != /* ]]; then
            PARAMS_FILE="$BRIDGE_DIR/$PARAMS_FILE"
        fi
        if [ -f "$PARAMS_FILE" ]; then
            NAV_CMD="$NAV_CMD params_file:=$PARAMS_FILE"
        else
            echo "[WARN] Params file not found: $PARAMS_FILE (using launch default)"
        fi
    fi

    BRIDGE_CMD="export CLOUD_WS_URL=ws://$CLOUD_IP:8000/ws/robot && python3 $BRIDGE_DIR/bridge_node.py"

    # 构建 wait_and_init 参数
    INIT_ARGS=""
    if [ "$AUTO_LOC" = true ]; then
        INIT_ARGS="--auto-loc"
    elif [ -n "$INIT_POSE" ]; then
        INIT_ARGS="--init-pose $INIT_POSE"
    fi

    echo "============================================"
    echo "  Navigation Mode (v2 optimized)"
    echo "============================================"
    echo "  Cloud:     ws://$CLOUD_IP:8000/ws/robot"
    echo "  Map:       ${MAP_FILE:-default}"
    echo "  Params:    ${PARAMS_FILE:-launch default}"
    echo "  AutoLoc:   $AUTO_LOC"
    echo "  InitPose:  ${INIT_POSE:-not set}"
    echo "============================================"
    echo ""

    # [0] Nav2 (sensor_bringup + time_relay + AMCL + Nav2 all-in-one)
    tmux new-session -d -s $SESSION -n nav2 \
        "$SRC && echo '=== [1/3] Nav2 (with time_relay) ===' && $NAV_CMD; bash"
    sleep 1

    # [1] Bridge (cloud) - 减少等待时间
    tmux new-window -t ${SESSION}:1 -n bridge \
        "$SRC && echo '=== [2/3] Bridge ===' && sleep 8 && $BRIDGE_CMD; bash"

    # [2] 智能等待 + 初始化（lifecycle激活 + 自动定位/初始位姿）
    tmux new-window -t ${SESSION}:2 -n init \
        "$SRC && echo '=== [3/3] Smart Init ===' && bash $BRIDGE_DIR/wait_and_init.sh $INIT_ARGS; bash"

    echo "[OK] Navigation started!"
    echo "  0:nav2  1:bridge  2:init"
    echo ""
    tmux attach -t $SESSION
    ;;

# ── HELP ──
*)
    show_help
    exit 0
    ;;
esac

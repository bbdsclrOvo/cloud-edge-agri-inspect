"""
一键演示启动器 - 自动发现网络 → 启动云端 → 部署 → SSH启动小车 → RViz

用法:
  python _start_demo.py slam    # 建图模式
  python _start_demo.py nav     # 导航模式
  python _start_demo.py full    # 完整演示(建图→导航)
"""
import os
import sys
import time
import json
import socket
import subprocess
import threading

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

DEFAULT_USER = "jetson"
DEFAULT_PASS = "yahboom"
DEFAULT_REMOTE_DIR = "/home/jetson/Desktop/strawberry_patrol"
# 自动查找最新地图（按文件名排序取最新）
def find_latest_map():
    maps_dir = os.path.join(SCRIPT_DIR, "car", "maps")
    try:
        yamls = sorted(
            [f for f in os.listdir(maps_dir) if f.endswith('.yaml')],
            reverse=True
        )
        if yamls:
            return f"maps/{yamls[0]}"
    except Exception:
        pass
    return "maps/map_20260324_213351.yaml"

DEFAULT_MAP = find_latest_map()


def print_step(step, total, msg):
    print(f"\n[{step}/{total}] {msg}")
    print("-" * 50)


def start_cloud_server():
    """后台启动云端服务器"""
    cloud_dir = os.path.join(SCRIPT_DIR, "cloud")
    # 检查端口是否已被占用（说明云端已经在运行）
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(1)
        result = s.connect_ex(("127.0.0.1", 8000))
        s.close()
        if result == 0:
            print("  云端服务已在运行 (端口8000)")
            return True
    except Exception:
        pass

    print("  启动云端服务器...")
    # 在新的cmd窗口中启动
    cmd = f'start "Cloud Server" cmd /k "cd /d {cloud_dir} && python -m uvicorn main:app --host 0.0.0.0 --port 8000"'
    os.system(cmd)

    # 等待服务器启动
    for i in range(15):
        time.sleep(1)
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(1)
            result = s.connect_ex(("127.0.0.1", 8000))
            s.close()
            if result == 0:
                print("  云端服务器已就绪!")
                return True
        except Exception:
            pass
        print(f"  等待云端启动... ({i+1}s)")

    print("  [WARN] 云端启动超时，可能需要手动检查")
    return False


def deploy_to_car(jetson_ip):
    """增量部署文件到小车"""
    from _deploy import deploy
    local_dir = os.path.join(SCRIPT_DIR, "car")
    return deploy(jetson_ip, DEFAULT_USER, DEFAULT_PASS, DEFAULT_REMOTE_DIR, local_dir, incremental=True)


def ssh_start_car(jetson_ip, local_ip, mode="nav", map_file=None):
    """SSH到小车启动导航/建图"""
    import paramiko

    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    ssh.connect(jetson_ip, username=DEFAULT_USER, password=DEFAULT_PASS, timeout=10)

    cd_cmd = f"cd {DEFAULT_REMOTE_DIR}"

    if mode == "slam":
        nav_cmd = f"./start_nav.sh slam --cloud {local_ip}"
    elif mode == "nav":
        map_arg = f"--map {map_file}" if map_file else f"--map {DEFAULT_MAP}"
        nav_cmd = f"./start_nav.sh nav --cloud {local_ip} {map_arg} --auto-loc"
    else:
        nav_cmd = f"./start_nav.sh slam --cloud {local_ip}"

    # 用 tmux detached 模式启动，不阻塞
    # 先 stop 旧 session，再启动新的
    full_cmd = f"{cd_cmd} && ./start_nav.sh stop 2>/dev/null; sleep 1 && {nav_cmd}"

    # 使用 nohup + detach 方式，让命令在后台运行
    # start_nav.sh 内部会创建 tmux session
    exec_cmd = f"bash -c '{cd_cmd} && ./start_nav.sh stop 2>/dev/null; {nav_cmd}'"

    print(f"  执行: {nav_cmd}")
    print(f"  (小车端 tmux session 'nav' 启动中...)")

    # 这里不能用 exec_command 因为 start_nav.sh 最后会 tmux attach
    # 所以我们用一个修改过的命令，不 attach
    detached_cmd = f"""bash -c '
        cd {DEFAULT_REMOTE_DIR}
        ./start_nav.sh stop 2>/dev/null
        sleep 1
        export DETACHED=1
        {nav_cmd}
    '"""

    # 实际上 start_nav.sh 里最后的 tmux attach 在非交互式SSH中会自动跳过
    _, stdout, stderr = ssh.exec_command(
        f"cd {DEFAULT_REMOTE_DIR} && ./start_nav.sh stop 2>/dev/null; sleep 1",
        timeout=10
    )
    stdout.read()  # 等待完成

    # 启动导航（后台）
    transport = ssh.get_transport()
    channel = transport.open_session()
    if mode == "slam":
        channel.exec_command(
            f"cd {DEFAULT_REMOTE_DIR} && "
            f"tmux new-session -d -s nav -n slam "
            f"'export ROS_DOMAIN_ID=30 && source /opt/ros/humble/setup.bash && "
            f"source $HOME/yahboomcar_ws/install/setup.bash 2>/dev/null; "
            f"source $HOME/M3Pro_ws/install/setup.bash 2>/dev/null; "
            f"source $HOME/Desktop/laser_slam_nav/install/setup.bash 2>/dev/null; "
            f"ros2 launch laser_slam_nav 03_slam_toolbox.launch.py; bash' && "
            f"sleep 2 && "
            f"tmux new-window -t nav:1 -n bridge "
            f"'export ROS_DOMAIN_ID=30 && source /opt/ros/humble/setup.bash && "
            f"source $HOME/yahboomcar_ws/install/setup.bash 2>/dev/null; "
            f"source $HOME/M3Pro_ws/install/setup.bash 2>/dev/null; "
            f"sleep 10 && export CLOUD_WS_URL=ws://{local_ip}:8000/ws/robot && "
            f"python3 {DEFAULT_REMOTE_DIR}/bridge_node.py; bash'"
        )
    else:
        map_path = f"{DEFAULT_REMOTE_DIR}/{map_file}" if map_file else f"{DEFAULT_REMOTE_DIR}/{DEFAULT_MAP}"
        params_path = f"{DEFAULT_REMOTE_DIR}/config/nav2_params.yaml"
        channel.exec_command(
            f"cd {DEFAULT_REMOTE_DIR} && "
            f"tmux new-session -d -s nav -n nav2 "
            f"'export ROS_DOMAIN_ID=30 && source /opt/ros/humble/setup.bash && "
            f"source $HOME/yahboomcar_ws/install/setup.bash 2>/dev/null; "
            f"source $HOME/M3Pro_ws/install/setup.bash 2>/dev/null; "
            f"source $HOME/Desktop/laser_slam_nav/install/setup.bash 2>/dev/null; "
            f"ros2 launch laser_slam_nav 05_nav2_amcl.launch.py map:={map_path} params_file:={params_path}; bash' && "
            f"sleep 2 && "
            f"tmux new-window -t nav:1 -n bridge "
            f"'export ROS_DOMAIN_ID=30 && source /opt/ros/humble/setup.bash && "
            f"source $HOME/yahboomcar_ws/install/setup.bash 2>/dev/null; "
            f"source $HOME/M3Pro_ws/install/setup.bash 2>/dev/null; "
            f"sleep 8 && export CLOUD_WS_URL=ws://{local_ip}:8000/ws/robot && "
            f"python3 {DEFAULT_REMOTE_DIR}/bridge_node.py; bash' && "
            f"sleep 1 && "
            f"tmux new-window -t nav:2 -n init "
            f"'export ROS_DOMAIN_ID=30 && source /opt/ros/humble/setup.bash && "
            f"source $HOME/Desktop/laser_slam_nav/install/setup.bash 2>/dev/null; "
            f"bash {DEFAULT_REMOTE_DIR}/wait_and_init.sh; bash'"
        )

    # 不等待完成，让它在后台运行
    time.sleep(3)
    print("  小车端启动指令已发送!")

    ssh.close()
    return True


def start_rviz(mode="nav"):
    """启动WSL2 RViz2"""
    rviz_config = "/home/bbds/rviz_config/nav2.rviz"
    wsl_cmd = (
        f"export LIBGL_ALWAYS_SOFTWARE=1 && "
        f"export ROS_DOMAIN_ID=30 && "
        f"source /opt/ros/humble/setup.bash && "
        f"rviz2 -d {rviz_config}"
    )
    cmd = f'start "RViz2" wsl -d Ubuntu-22.04 -- bash -c "{wsl_cmd}"'
    os.system(cmd)
    print("  RViz2 启动中... (WSL2窗口)")
    return True


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "nav"
    total_steps = 4

    print(f"\n  演示模式: {mode}")
    print(f"  ({'SLAM建图' if mode == 'slam' else '导航巡检' if mode == 'nav' else '完整演示'})")

    # Step 1: 网络发现
    print_step(1, total_steps, "自动发现网络")
    from auto_discover import discover
    result = discover(verbose=True)
    if not result:
        print("\n[ERROR] 找不到小车，请检查网络!")
        sys.exit(1)

    jetson_ip = result["jetson_ip"]
    local_ip = result["local_ip"]

    # Step 2: 启动云端
    print_step(2, total_steps, "启动云端服务器")
    start_cloud_server()

    # Step 3: 部署 + 启动小车
    print_step(3, total_steps, "部署并启动小车")
    print("  [部署] 增量上传文件...")
    deploy_to_car(jetson_ip)
    print()

    if mode == "full":
        print("  [启动] SLAM建图模式")
        ssh_start_car(jetson_ip, local_ip, mode="slam")
        print()
        print("  建图完成后，在小车SSH中执行:")
        print(f"    cd {DEFAULT_REMOTE_DIR}")
        print(f"    ./start_nav.sh save")
        print(f"    ./start_nav.sh stop")
        print(f"    ./start_nav.sh nav --cloud {local_ip} --auto-loc")
    else:
        print(f"  [启动] {mode}模式")
        ssh_start_car(jetson_ip, local_ip, mode=mode)

    # Step 4: 启动 RViz
    print_step(4, total_steps, "启动RViz2可视化")
    start_rviz(mode)

    # 完成
    print()
    print("=" * 50)
    print("  一键启动完成!")
    print("=" * 50)
    print()
    print(f"  小车: {jetson_ip} (tmux session 'nav')")
    print(f"  云端: http://localhost:8000")
    print(f"  RViz: WSL2 窗口")
    print()
    print("  有用的命令:")
    print(f"    ssh {DEFAULT_USER}@{jetson_ip}")
    print(f"    tmux attach -t nav          # 查看小车终端")
    print(f"    ./start_nav.sh stop         # 停止小车")
    print()

    if mode == "nav":
        print("  等待约20秒后，小车将自动完成定位!")
        print("  在网页控制面板 http://localhost:8000 发送导航目标")
    elif mode == "slam":
        print("  用手柄遥控小车建图，完成后:")
        print(f"    ./start_nav.sh save")
        print(f"    ./start_nav.sh stop")


if __name__ == "__main__":
    main()

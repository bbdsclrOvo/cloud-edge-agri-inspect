"""
部署 car/ 目录到 Jetson（递归上传，支持自动发现+增量部署）

用法:
  python _deploy.py --auto --local-dir car/                 # 自动发现IP
  python _deploy.py --host 10.x.x.x --local-dir car/       # 手动指定IP
  python _deploy.py --auto --local-dir car/ --incremental   # 增量部署（默认开启）

兼容旧用法:
  python _deploy.py HOST USER PASS REMOTE_DIR LOCAL_DIR
"""
import sys
import os
import argparse
import hashlib
import json
import time
import stat

import paramiko

# 默认配置
DEFAULT_USER = "jetson"
DEFAULT_PASS = "yahboom"
DEFAULT_REMOTE_DIR = "/home/jetson/Desktop/strawberry_patrol"
HASH_CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".deploy_hashes")


def resolve_remote_path(ssh, path):
    """Resolve ~ to actual home directory on remote."""
    if path.startswith("~/") or path == "~":
        _, stdout, _ = ssh.exec_command("echo $HOME")
        home = stdout.read().decode().strip()
        path = path.replace("~", home, 1)
    return path


def ensure_remote_dir(ssh, sftp, path):
    """Create remote directory (wait until it exists)."""
    try:
        sftp.stat(path)
    except FileNotFoundError:
        print(f"  [创建] {path}/")
        ssh.exec_command(f"mkdir -p {path}")
        for _ in range(10):
            time.sleep(0.3)
            try:
                sftp.stat(path)
                break
            except FileNotFoundError:
                pass


def file_hash(filepath):
    """计算文件MD5"""
    h = hashlib.md5()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def load_hash_cache():
    """读取上次部署的文件hash"""
    try:
        if os.path.exists(HASH_CACHE_FILE):
            with open(HASH_CACHE_FILE, "r") as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def save_hash_cache(hashes):
    """保存本次部署的文件hash"""
    try:
        with open(HASH_CACHE_FILE, "w") as f:
            json.dump(hashes, f, indent=2)
    except Exception:
        pass


def deploy(host, user, pwd, remote_dir, local_dir, incremental=True):
    """部署文件到远程Jetson"""
    print(f"[连接] {user}@{host}")
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    ssh.connect(host, username=user, password=pwd, timeout=10)
    print("[OK] SSH 连接成功")

    remote_dir = resolve_remote_path(ssh, remote_dir)
    print(f"[目标] {remote_dir}")

    sftp = ssh.open_sftp()
    ensure_remote_dir(ssh, sftp, remote_dir)

    # 增量部署：对比文件hash
    old_hashes = load_hash_cache() if incremental else {}
    new_hashes = {}

    local_dir = local_dir.rstrip("/\\")
    uploaded = 0
    skipped = 0

    for root, dirs, files in os.walk(local_dir):
        # 跳过 __pycache__
        dirs[:] = [d for d in dirs if d != "__pycache__"]

        rel_root = os.path.relpath(root, local_dir).replace("\\", "/")
        if rel_root == ".":
            remote_root = remote_dir
        else:
            remote_root = f"{remote_dir}/{rel_root}"
            ensure_remote_dir(ssh, sftp, remote_root)

        for fname in files:
            local_path = os.path.join(root, fname)
            remote_path = f"{remote_root}/{fname}"
            rel_display = f"{rel_root}/{fname}" if rel_root != "." else fname

            # 计算hash
            current_hash = file_hash(local_path)
            new_hashes[rel_display] = current_hash

            # 增量检查
            if incremental and old_hashes.get(rel_display) == current_hash:
                skipped += 1
                continue

            size = os.path.getsize(local_path)
            print(f"  [上传] {rel_display} ({size} bytes)")
            sftp.put(local_path, remote_path)
            uploaded += 1

            # .sh / .py 文件加执行权限
            if fname.endswith((".sh", ".py")):
                sftp.chmod(remote_path, stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP)

    sftp.close()
    save_hash_cache(new_hashes)

    print(f"\n[完成] 上传 {uploaded} 个文件, 跳过 {skipped} 个未变更文件")

    ssh.close()
    return True


def auto_discover_and_deploy(local_dir, incremental=True):
    """自动发现小车并部署"""
    # 导入同目录的 auto_discover 模块
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from auto_discover import discover

    print("[发现] 正在自动检测小车...")
    result = discover(verbose=True)

    if not result:
        print("\n[ERROR] 自动发现失败！")
        print("  手动用法: python _deploy.py --host <小车IP> --local-dir car/")
        return False

    jetson_ip = result["jetson_ip"]
    local_ip = result["local_ip"]

    print(f"\n[部署] 开始上传文件到 {jetson_ip}...")
    success = deploy(jetson_ip, DEFAULT_USER, DEFAULT_PASS, DEFAULT_REMOTE_DIR, local_dir, incremental)

    if success:
        print()
        print("=" * 50)
        print("  Deploy OK!")
        print()
        print(f"  小车IP: {jetson_ip}")
        print(f"  本机IP: {local_ip}")
        print()
        print(f"  SSH到小车:")
        print(f"    ssh {DEFAULT_USER}@{jetson_ip}")
        print(f"    cd {DEFAULT_REMOTE_DIR}")
        print(f"    ./start_nav.sh slam --cloud {local_ip}")
        print(f"    ./start_nav.sh nav  --cloud {local_ip} --auto-loc")
        print("=" * 50)

    return success


def main():
    # 兼容旧的位置参数用法
    if len(sys.argv) >= 6 and not sys.argv[1].startswith("-"):
        host, user, pwd, remote_dir, local_dir = sys.argv[1:6]
        success = deploy(host, user, pwd, remote_dir, local_dir, incremental=True)
        sys.exit(0 if success else 1)

    # 新的参数解析
    parser = argparse.ArgumentParser(description="部署车端文件到Jetson")
    parser.add_argument("--auto", action="store_true", help="自动发现小车IP")
    parser.add_argument("--host", type=str, help="手动指定小车IP")
    parser.add_argument("--local-dir", type=str, default="car", help="本地目录(默认car/)")
    parser.add_argument("--remote-dir", type=str, default=DEFAULT_REMOTE_DIR, help="远程目录")
    parser.add_argument("--no-incremental", action="store_true", help="禁用增量部署，全量上传")

    args = parser.parse_args()
    local_dir = args.local_dir.rstrip("/\\")

    # 确保local_dir存在
    if not os.path.isabs(local_dir):
        local_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), local_dir)
    if not os.path.isdir(local_dir):
        print(f"[ERROR] 目录不存在: {local_dir}")
        sys.exit(1)

    incremental = not args.no_incremental

    if args.auto:
        success = auto_discover_and_deploy(local_dir, incremental)
    elif args.host:
        print(f"[手动] 使用指定IP: {args.host}")
        success = deploy(args.host, DEFAULT_USER, DEFAULT_PASS, args.remote_dir, local_dir, incremental)
    else:
        # 默认自动发现
        success = auto_discover_and_deploy(local_dir, incremental)

    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()

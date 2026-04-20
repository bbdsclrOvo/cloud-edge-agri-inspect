"""
网络自动发现模块 - 自动检测小车IP和本机IP
解决手机热点IP变动问题，不再需要硬编码IP

用法:
  python auto_discover.py              # 自动发现并打印结果
  python auto_discover.py --json       # JSON输出（供其他脚本调用）

原理:
  1. 获取本机所有网络接口IP和子网
  2. 优先尝试缓存的上次成功IP（秒级验证）
  3. 缓存失效则扫描子网，探测SSH端口(22)
  4. 用已知凭据(jetson/yahboom)验证是小车
  5. 确定本机与小车同子网的IP
"""
import os
import sys
import json
import time
import socket
import struct
import hashlib
import ipaddress
import concurrent.futures

JETSON_USER = "jetson"
JETSON_PASS = "yahboom"
SSH_PORT = 22
CLOUD_PORT = 8000
CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".last_network")
SCAN_TIMEOUT = 1.0       # 单个IP连接超时
MAX_WORKERS = 50          # 并发扫描线程数
CACHE_MAX_AGE = 3600      # 缓存最长有效期(秒)


def get_local_interfaces():
    """获取本机所有非回环IPv4地址及其子网信息"""
    interfaces = []
    try:
        # 通过连接外部地址获取默认出口IP
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        # 用一个不存在的地址，不会真正发包
        s.connect(("8.8.8.8", 80))
        default_ip = s.getsockname()[0]
        s.close()
    except Exception:
        default_ip = None

    # 获取所有本机IP
    hostname = socket.gethostname()
    try:
        addrs = socket.getaddrinfo(hostname, None, socket.AF_INET)
        seen = set()
        for addr in addrs:
            ip = addr[4][0]
            if ip not in seen and not ip.startswith("127."):
                seen.add(ip)
                # 猜测子网掩码（热点通常是/24）
                interfaces.append({
                    "ip": ip,
                    "network": str(ipaddress.IPv4Network(f"{ip}/24", strict=False)),
                    "is_default": ip == default_ip,
                })
    except Exception:
        pass

    # 确保默认IP在列表中
    if default_ip and default_ip not in {i["ip"] for i in interfaces}:
        interfaces.insert(0, {
            "ip": default_ip,
            "network": str(ipaddress.IPv4Network(f"{default_ip}/24", strict=False)),
            "is_default": True,
        })

    return interfaces


def check_ssh_port(ip, timeout=SCAN_TIMEOUT):
    """检测目标IP的SSH端口是否开放"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        result = s.connect_ex((ip, SSH_PORT))
        s.close()
        return result == 0
    except Exception:
        return False


def verify_jetson(ip, timeout=3):
    """通过SSH凭据验证是否为Jetson小车"""
    try:
        import paramiko
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        ssh.connect(ip, port=SSH_PORT, username=JETSON_USER, password=JETSON_PASS, timeout=timeout)
        # 验证hostname
        _, stdout, _ = ssh.exec_command("hostname")
        hostname = stdout.read().decode().strip()
        ssh.close()
        return True, hostname
    except Exception as e:
        return False, str(e)


def scan_subnet(network_str):
    """扫描子网中SSH端口开放的IP"""
    network = ipaddress.IPv4Network(network_str, strict=False)
    hosts = [str(ip) for ip in network.hosts()]

    open_ips = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        future_to_ip = {executor.submit(check_ssh_port, ip): ip for ip in hosts}
        for future in concurrent.futures.as_completed(future_to_ip):
            ip = future_to_ip[future]
            try:
                if future.result():
                    open_ips.append(ip)
            except Exception:
                pass

    return open_ips


def load_cache():
    """读取缓存的网络配置"""
    try:
        if not os.path.exists(CACHE_FILE):
            return None
        with open(CACHE_FILE, "r") as f:
            data = json.load(f)
        # 检查缓存是否过期
        if time.time() - data.get("timestamp", 0) > CACHE_MAX_AGE:
            return None
        return data
    except Exception:
        return None


def save_cache(jetson_ip, local_ip, hostname=""):
    """保存网络配置到缓存"""
    data = {
        "jetson_ip": jetson_ip,
        "local_ip": local_ip,
        "hostname": hostname,
        "timestamp": time.time(),
    }
    try:
        with open(CACHE_FILE, "w") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass


def discover(verbose=True):
    """
    自动发现小车IP和本机IP

    Returns:
        dict: {"jetson_ip": str, "local_ip": str, "hostname": str} or None
    """
    # Step 1: 尝试缓存
    cache = load_cache()
    if cache:
        jetson_ip = cache["jetson_ip"]
        if verbose:
            print(f"[缓存] 尝试上次的小车IP: {jetson_ip}")
        if check_ssh_port(jetson_ip, timeout=2):
            ok, hostname = verify_jetson(jetson_ip, timeout=3)
            if ok:
                if verbose:
                    print(f"[OK] 小车在线: {jetson_ip} ({hostname})")
                    print(f"[OK] 本机IP: {cache['local_ip']}")
                return cache
            else:
                if verbose:
                    print(f"[WARN] SSH端口开放但验证失败: {hostname}")
        else:
            if verbose:
                print(f"[WARN] 缓存IP不可达，开始扫描...")

    # Step 2: 获取本机网络接口
    interfaces = get_local_interfaces()
    if not interfaces:
        if verbose:
            print("[ERROR] 未检测到网络接口")
        return None

    if verbose:
        print(f"\n[扫描] 检测到 {len(interfaces)} 个网络接口:")
        for iface in interfaces:
            mark = " (默认出口)" if iface["is_default"] else ""
            print(f"  {iface['ip']}  子网: {iface['network']}{mark}")
        print()

    # Step 3: 按优先级扫描（默认出口接口优先）
    interfaces.sort(key=lambda x: not x["is_default"])

    for iface in interfaces:
        network = iface["network"]
        local_ip = iface["ip"]

        if verbose:
            print(f"[扫描] 扫描子网 {network} ...")

        open_ips = scan_subnet(network)

        if verbose:
            print(f"  发现 {len(open_ips)} 个SSH设备: {open_ips}")

        # 排除自己
        candidates = [ip for ip in open_ips if ip != local_ip]

        for ip in candidates:
            if verbose:
                print(f"  [验证] {ip} ...")
            ok, hostname = verify_jetson(ip, timeout=3)
            if ok:
                if verbose:
                    print(f"\n{'=' * 50}")
                    print(f"  小车发现成功!")
                    print(f"  小车IP:   {ip} ({hostname})")
                    print(f"  本机IP:   {local_ip}")
                    print(f"{'=' * 50}")

                result = {
                    "jetson_ip": ip,
                    "local_ip": local_ip,
                    "hostname": hostname,
                }
                save_cache(**result)
                return result

    if verbose:
        print("\n[ERROR] 未找到小车！请检查:")
        print("  1. 小车已开机且连接到同一热点")
        print("  2. 电脑已连接到手机热点")
        print("  3. 小车SSH服务正常 (端口22)")
    return None


def main():
    """命令行入口"""
    json_mode = "--json" in sys.argv

    if json_mode:
        result = discover(verbose=False)
        if result:
            print(json.dumps(result))
            sys.exit(0)
        else:
            print(json.dumps({"error": "discovery_failed"}))
            sys.exit(1)
    else:
        print("=" * 50)
        print("  网络自动发现 - 寻找小车")
        print("=" * 50)
        print()
        result = discover(verbose=True)
        if not result:
            sys.exit(1)
        print()
        print("提示: 下次启动会优先使用缓存IP（更快）")


if __name__ == "__main__":
    main()

"""云端服务启动脚本 - 支持自动网络发现"""
import os
import sys
import socket
import subprocess

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(os.path.join(SCRIPT_DIR, "cloud"))

print("=" * 50)
print("  Strawberry Patrol - Cloud Server")
print("=" * 50)
print()

# 首次安装依赖
flag = os.path.join(SCRIPT_DIR, "cloud", ".deps_ok")
if not os.path.exists(flag):
    print("[first run] Installing dependencies...")
    ret = subprocess.call([sys.executable, "-m", "pip", "install", "-r", "requirements.txt"])
    if ret != 0:
        print("[ERROR] pip install failed!")
        input("Press Enter to exit...")
        sys.exit(1)
    open(flag, "w").write("ok")
    print("[OK] Dependencies installed.\n")

# 智能IP检测：优先使用auto_discover的缓存，否则显示所有IP
print("-" * 50)
best_ip = None

try:
    sys.path.insert(0, SCRIPT_DIR)
    from auto_discover import load_cache, get_local_interfaces

    cache = load_cache()
    if cache and cache.get("local_ip"):
        best_ip = cache["local_ip"]
        jetson_ip = cache.get("jetson_ip", "?")
        print(f"  本机IP (热点网络): {best_ip}")
        print(f"  小车IP (上次发现): {jetson_ip}")
        print()
        print(f"  小车启动命令:")
        print(f"    ./start_nav.sh nav --cloud {best_ip} --auto-loc")
    else:
        print("  Your IP addresses:")
        interfaces = get_local_interfaces()
        for iface in interfaces:
            mark = " <<<" if iface["is_default"] else ""
            print(f"    {iface['ip']}{mark}")
            if iface["is_default"]:
                best_ip = iface["ip"]
        print()
        print("  On the car, run:")
        print(f"  ./start_nav.sh nav --cloud <IP_ABOVE> --auto-loc")
except ImportError:
    # auto_discover不可用，fallback到原来的方式
    print("  Your IP addresses:")
    try:
        hostname = socket.gethostname()
        addrs = socket.getaddrinfo(hostname, None, socket.AF_INET)
        seen = set()
        for addr in addrs:
            ip = addr[4][0]
            if ip not in seen and not ip.startswith("127."):
                print(f"    {ip}")
                seen.add(ip)
    except Exception:
        print("    (could not detect IP)")

print("-" * 50)
print()
print("[START] FastAPI server on 0.0.0.0:8000")
print("  Web UI:  http://localhost:8000")
print("  API Doc: http://localhost:8000/docs")
print()

# 启动 uvicorn
os.execv(sys.executable, [
    sys.executable, "-m", "uvicorn",
    "main:app", "--host", "0.0.0.0", "--port", "8000"
])

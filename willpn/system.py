import os
import platform
import shutil
import time


def _read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def _cpu():
    values = [int(v) for v in _read("/proc/stat").split("\n", 1)[0].split()[1:9]]
    return (values[3] + values[4], sum(values)) if len(values) >= 5 else (0, 0)


def info():
    release = dict(line.split("=", 1) for line in _read("/etc/os-release").splitlines() if "=" in line)
    return {
        "hostname": platform.node(),
        "os": release.get("PRETTY_NAME", "Linux").strip('"'),
        "kernel": platform.release(),
        "arch": platform.machine(),
        "python": platform.python_version(),
        "cpu_count": os.cpu_count(),
    }


def usage(data_dir):
    idle1, total1 = _cpu()
    time.sleep(0.25)
    idle2, total2 = _cpu()
    total = total2 - total1

    mem = {}
    for line in _read("/proc/meminfo").splitlines():
        key, _, value = line.partition(":")
        if value.split():
            mem[key] = int(value.split()[0]) * 1024

    received = sent = 0
    for line in _read("/proc/net/dev").splitlines()[2:]:
        name, _, values = line.partition(":")
        columns = values.split()
        if name.strip() != "lo" and len(columns) >= 9:
            received += int(columns[0])
            sent += int(columns[8])

    disk = shutil.disk_usage(str(data_dir))
    uptime = _read("/proc/uptime").split()
    return {
        "cpu_percent": round(100 * (1 - (idle2 - idle1) / total), 1) if total > 0 else 0,
        "load": list(os.getloadavg()),
        "memory": {"total": mem.get("MemTotal", 0),
                   "used": mem.get("MemTotal", 0) - mem.get("MemAvailable", 0)},
        "swap": {"total": mem.get("SwapTotal", 0), "used": mem.get("SwapTotal", 0) - mem.get("SwapFree", 0)},
        "disk": {"total": disk.total, "used": disk.used},
        "network": {"received": received, "sent": sent},
        "uptime": int(float(uptime[0])) if uptime else 0,
    }

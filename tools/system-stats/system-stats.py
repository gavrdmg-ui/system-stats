#!/usr/bin/env python3
"""system-stats tool: local system diagnostics as a JSON report.

Arguments arrive as JSON in TOOL_ARGS, stdout is
the tool result. Read-only, stdlib only. One requested section prints its
result unwrapped; several print an object keyed by section name. Invalid
arguments print {"error": ...} and exit 1; a failed collector puts "error"
inside its section while the tool still exits 0.
"""

import ctypes
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time

# Configure stdout for UTF-8 on Windows
if platform.system() == "Windows":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SYSTEM = platform.system()  # "Darwin" | "Linux" | "Windows"
DEFAULT_TOP_N = 5
MAX_TOP_N = 100
DEFAULT_BENCH_MB = 64
MAX_BENCH_MB = 1024
CMD_TIMEOUT = 10


def _run(cmd):
    """Run a command; on Windows use shell=True for built-in commands."""
    return subprocess.run(
        cmd, capture_output=True, text=True, timeout=CMD_TIMEOUT,
        check=True, shell=(SYSTEM == "Windows")
    ).stdout


def _section(fn):
    """Run a collector; on failure report the error inside the section."""
    try:
        return fn()
    except Exception as e:
        return {"error": str(e)}


def collect_load():
    cpu_count = os.cpu_count() or 1
    if SYSTEM == "Windows":
        return _load_windows(cpu_count)
    l1, l5, l15 = os.getloadavg()
    return {
        "loadavg_1m": round(l1, 2),
        "loadavg_5m": round(l5, 2),
        "loadavg_15m": round(l15, 2),
        "cpu_count": cpu_count,
    }


def _filetime_to_int(ft):
    """Convert a FILETIME struct to an integer count of 100-ns units."""
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


def _system_times():
    """Return (idle, kernel, user) CPU times in 100-ns units via GetSystemTimes.

    Kernel time includes idle time; user time excludes it.
    """

    class FILETIME(ctypes.Structure):
        _fields_ = [
            ("dwLowDateTime", ctypes.c_ulong),
            ("dwHighDateTime", ctypes.c_ulong),
        ]

    idle, kernel, user = FILETIME(), FILETIME(), FILETIME()
    if not ctypes.windll.kernel32.GetSystemTimes(
        ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
    ):
        raise OSError("GetSystemTimes failed")
    return (
        _filetime_to_int(idle),
        _filetime_to_int(kernel),
        _filetime_to_int(user),
    )


def _load_windows(cpu_count):
    """Measure CPU load on Windows via GetSystemTimes deltas.

    Samples idle/kernel/user CPU times over a short interval and derives the
    busy fraction. Windows has no load average, so loadavg fields are
    approximated as the busy fraction scaled by the core count.
    """
    try:
        idle1, kernel1, user1 = _system_times()
        time.sleep(0.5)
        idle2, kernel2, user2 = _system_times()

        idle_delta = idle2 - idle1
        total_delta = (kernel2 + user2) - (kernel1 + user1)
        if total_delta <= 0 or idle_delta < 0:
            raise ValueError("non-monotonic CPU time counters")

        cpu_usage = round(min(100.0, max(0.0, (1 - idle_delta / total_delta) * 100)), 2)

        return {
            "loadavg_1m": round(cpu_usage / 100 * cpu_count, 2),
            "loadavg_5m": round(cpu_usage / 100 * cpu_count, 2),
            "loadavg_15m": round(cpu_usage / 100 * cpu_count, 2),
            "cpu_count": cpu_count,
            "cpu_usage_pct": cpu_usage,
        }
    except Exception as e:
        return {
            "loadavg_1m": 0,
            "loadavg_5m": 0,
            "loadavg_15m": 0,
            "cpu_count": cpu_count,
            "error": f"load measurement failed: {e}",
        }


def collect_mem():
    if SYSTEM == "Darwin":
        return _mem_darwin()
    if SYSTEM == "Linux":
        return _mem_linux()
    if SYSTEM == "Windows":
        return _mem_windows()
    return {"error": f"unsupported platform: {SYSTEM}"}


def _mem_windows():
    """Get memory info on Windows via ctypes GlobalMemoryStatusEx."""
    try:
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        msex = MEMORYSTATUSEX()
        msex.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(msex))

        return {
            "total_bytes": msex.ullTotalPhys,
            "used_bytes": msex.ullTotalPhys - msex.ullAvailPhys,
            "available_bytes": msex.ullAvailPhys,
        }
    except Exception as e:
        return {"error": str(e)}


def _mem_darwin():
    total = int(_run(["sysctl", "-n", "hw.memsize"]).strip())
    out = _run(["vm_stat"])
    page_size = int(re.search(r"page size of (\d+) bytes", out).group(1))
    pages = {
        name: int(count)
        for name, count in re.findall(r"Pages ([\w ]+):\s+(\d+)\.", out)
    }

    def get(*names):
        return sum(pages.get(n, 0) for n in names) * page_size

    return {
        "total_bytes": total,
        "used_bytes": get("active", "wired", "wired down", "occupied by compressor"),
        "available_bytes": get("free", "inactive", "speculative"),
    }


def _mem_linux():
    info = {}
    for line in open("/proc/meminfo"):
        key, rest = line.split(":", 1)
        info[key] = int(rest.strip().split()[0]) * 1024  # kB -> bytes
    return {
        "total_bytes": info["MemTotal"],
        "used_bytes": info["MemTotal"] - info.get("MemAvailable", info["MemFree"]),
        "available_bytes": info.get("MemAvailable", info["MemFree"]),
    }


def collect_disk():
    if SYSTEM == "Windows":
        return _disk_windows()
    usage = shutil.disk_usage("/")
    return {
        "path": "/",
        "total_bytes": usage.total,
        "used_bytes": usage.used,
        "free_bytes": usage.free,
        "used_pct": round(usage.used / usage.total * 100, 1),
    }


def _disk_windows():
    """Get disk usage for C: drive on Windows."""
    try:
        usage = shutil.disk_usage("C:\\")
        return {
            "path": "C:\\",
            "total_bytes": usage.total,
            "used_bytes": usage.used,
            "free_bytes": usage.free,
            "used_pct": round(usage.used / usage.total * 100, 1),
        }
    except Exception as e:
        return {"error": str(e)}


def _uptime_seconds():
    if SYSTEM == "Darwin":
        out = _run(["sysctl", "-n", "kern.boottime"])
        return time.time() - float(re.search(r"sec = (\d+)", out).group(1))
    if SYSTEM == "Linux":
        return float(open("/proc/uptime").read().split()[0])
    raise ValueError(f"unsupported platform: {SYSTEM}")


def collect_uptime():
    if SYSTEM == "Windows":
        return _uptime_windows()
    total = int(_uptime_seconds())
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    return {
        "uptime_seconds": total,
        "uptime_human": f"{days}d {hours}h {rem // 60}m",
    }


def _uptime_windows():
    """Get system uptime on Windows via GetTickCount64."""
    try:
        tick = ctypes.windll.kernel32.GetTickCount64()
        total_seconds = tick // 1000
        days, rem = divmod(total_seconds, 86400)
        hours, rem = divmod(rem, 3600)
        return {
            "uptime_seconds": total_seconds,
            "uptime_human": f"{days}d {hours}h {rem // 60}m",
        }
    except Exception as e:
        return {"error": str(e)}


def collect_top(top_n):
    if SYSTEM == "Darwin":
        cmd = ["ps", "-Ao", "pid=,pcpu=,pmem=,comm=", "-r"]
    elif SYSTEM == "Linux":
        cmd = ["ps", "-eo", "pid=,pcpu=,pmem=,comm=", "--sort=-pcpu"]
    elif SYSTEM == "Windows":
        return _top_windows(top_n)
    else:
        return {"error": f"unsupported platform: {SYSTEM}"}
    out = _run(cmd)
    procs = []
    for line in out.splitlines()[:top_n]:
        pid, cpu, mem, comm = line.split(None, 3)
        procs.append(
            {"pid": int(pid), "cpu_pct": float(cpu), "mem_pct": float(mem), "cmd": comm.strip()}
        )
    return {"processes": procs}


def _top_windows(top_n):
    """Get top processes by CPU usage on Windows via PowerShell WMI.

    Uses Win32_PerfFormattedData_PerfProc_Process for real-time CPU %,
    which provides pre-formatted performance data from the OS.
    """
    try:
        # Use PerfFormattedData for real-time CPU percentage
        script = (
            "Get-CimInstance Win32_PerfFormattedData_PerfProc_Process | "
            "Where-Object {{ $_.Name -ne '_Total' -and $_.Name -ne 'N/A' -and $_.Name -ne 'Idle' }} | "
            "Select-Object Name, IDProcess, PercentProcessorTime, WorkingSet | "
            "Sort-Object PercentProcessorTime -Descending | "
            "Select-Object -First {0} | "
            "ConvertTo-Json -Compress"
        ).format(top_n)
        out = _run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script])
        try:
            data = json.loads(out)
            if isinstance(data, dict):
                data = [data]
            procs = []
            for item in data:
                procs.append(
                    {
                        "pid": int(item.get("IDProcess") or 0),
                        "cpu_pct": round(float(item.get("PercentProcessorTime") or 0), 2),
                        "mem_bytes": int(item.get("WorkingSet") or 0),
                        "cmd": item.get("Name") or "unknown",
                    }
                )
            return {"processes": procs}
        except json.JSONDecodeError:
            return {"error": f"Failed to parse PowerShell JSON output: {out[:200]}"}
    except Exception as e:
        return {"error": str(e)}


def collect_ports():
    if SYSTEM == "Darwin":
        return _ports_darwin()
    if SYSTEM == "Linux":
        return _ports_linux()
    if SYSTEM == "Windows":
        return _ports_windows()
    return {"error": f"unsupported platform: {SYSTEM}"}


def _ports_darwin():
    out = _run(["lsof", "+c", "0", "-nP", "-iTCP", "-sTCP:LISTEN"])
    seen = {}
    for line in out.splitlines()[1:]:
        parts = line.split()
        m = re.search(r":(\d+) \(LISTEN\)", line)
        if m:
            seen.setdefault((int(m.group(1)), parts[0]), None)
    return {
        "listening": [
            {"port": port, "process": cmd} for port, cmd in sorted(seen)
        ]
    }


def _ports_linux():
    try:
        out = _run(["ss", "-tlnp"])
        ports = []
        for line in out.splitlines()[1:]:
            m = re.search(r":(\d+)\s", line)
            if m:
                port = int(m.group(1))
                proc_m = re.search(r'users:\(\("[^"]*"\s*,\s*pid=(\d+)', line)
                proc_name = "unknown"
                if proc_m:
                    proc_name = f"pid:{proc_m.group(1)}"
                ports.append({"port": port, "process": proc_name})
        return {"listening": ports}
    except Exception:
        # Fallback to netstat
        out = _run(["netstat", "-tlnp"])
        ports = []
        for line in out.splitlines():
            if "LISTEN" in line:
                parts = line.split()
                for p in parts:
                    m = re.match(r":(\d+)$", p)
                    if m:
                        ports.append({"port": int(m.group(1)), "process": "unknown"})
                        break
        return {"listening": ports}


def _ports_windows():
    """Get listening TCP ports on Windows via PowerShell."""
    try:
        script = (
            "Get-NetTCPConnection -State Listen | "
            "Select-Object LocalPort, OwningProcess | "
            "Sort-Object LocalPort | "
            "Format-Table -HideTableHeaders -AutoSize | Out-String -Width 1024"
        )
        out = _run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script])
        ports = []
        for line in out.strip().splitlines():
            line = line.strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) >= 2:
                try:
                    port = int(parts[0])
                    pid = int(parts[1])
                    # Try to get process name
                    try:
                        proc_script = (
                            "(Get-Process -Id {0}).ProcessName"
                        ).format(pid)
                        proc_name = _run([
                            "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                            "-Command", proc_script
                        ]).strip()
                    except Exception:
                        proc_name = f"pid:{pid}"
                    ports.append({"port": port, "process": proc_name})
                except (ValueError, IndexError):
                    continue
        return {"listening": ports}
    except Exception as e:
        return {"error": str(e)}


def collect_bench(mb):
    block = os.urandom(1024 * 1024)
    start = time.perf_counter()
    h = hashlib.sha256()
    for _ in range(mb):
        h.update(block)
    elapsed = time.perf_counter() - start
    return {
        "mb_hashed": mb,
        "seconds": round(elapsed, 3),
        "mb_per_sec": round(mb / elapsed, 1),
        "algo": "sha256",
    }


SECTIONS = {
    "load": collect_load,
    "mem": collect_mem,
    "disk": collect_disk,
    "uptime": collect_uptime,
    "top": collect_top,
    "ports": collect_ports,
    "bench": collect_bench,
}


def _int_arg(args, name, default, lo, hi):
    v = args.get(name, default)
    if isinstance(v, bool) or not isinstance(v, int):
        raise ValueError(f"{name} must be an integer, got {v!r}")
    if not lo <= v <= hi:
        raise ValueError(f"{name} must be {lo}..{hi}, got {v}")
    return v


def main() -> int:
    try:
        args = json.loads(os.environ.get("TOOL_ARGS", "{}"))
        if not isinstance(args, dict):
            raise ValueError("TOOL_ARGS must be a JSON object")
        section = args.get("section", "load,mem,disk")
        if not isinstance(section, str):
            raise ValueError(f"section must be a string, got {section!r}")
        names = list(dict.fromkeys(s.strip() for s in section.split(",") if s.strip()))
        if not names:
            raise ValueError("section must not be empty")
        if "all" in names:
            if len(names) > 1:
                raise ValueError("'all' cannot be combined with other sections")
            names = list(SECTIONS)
        else:
            bad = sorted(set(names) - set(SECTIONS))
            if bad:
                raise ValueError(
                    f"unknown section(s): {', '.join(bad)} "
                    f"(valid: all, {', '.join(SECTIONS)})"
                )
        top_n = _int_arg(args, "top_n", DEFAULT_TOP_N, 1, MAX_TOP_N)
        mb = _int_arg(args, "mb", DEFAULT_BENCH_MB, 1, MAX_BENCH_MB)
    except (ValueError, TypeError) as e:
        print(json.dumps({"error": f"invalid arguments: {e}"}))
        return 1

    report = {}
    for name in names:
        fn = SECTIONS[name]
        if name == "top":
            report[name] = _section(lambda: fn(top_n))
        elif name == "bench":
            report[name] = _section(lambda: fn(mb))
        else:
            report[name] = _section(fn)

    output = json.dumps(report if len(report) > 1 else report[names[0]], indent=2)
    print(output)
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())

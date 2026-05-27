#!/usr/bin/env python3
"""
ROG Flow X Power Control - Web Monitoring & Control Server
AMD AI Max 395 (Strix Halo) — Pure stdlib, no external dependencies.

Usage:
    sudo python3 rogpower-server.py [--port PORT] [--host HOST]
    Then open http://localhost:8080 in your browser.
"""

import json
import os
import sys
import time
import struct
import socket
import threading
import subprocess
from pathlib import Path
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

# ─── Sysfs Paths ────────────────────────────────────────────────────────────

RAPL_ENERGY      = "/sys/class/powercap/intel-rapl:0/energy_uj"
RAPL_MAX_RANGE   = "/sys/class/powercap/intel-rapl:0/max_energy_range_uj"
PLATFORM_PROFILE = "/sys/firmware/acpi/platform_profile"
THERMAL_POLICY   = "/sys/devices/platform/asus-nb-wmi/throttle_thermal_policy"
CPU_BOOST        = "/sys/devices/system/cpu/cpufreq/boost"
BAT_STATUS       = "/sys/class/power_supply/BAT0/status"
BAT_POWER        = "/sys/class/power_supply/BAT0/power_now"
BAT_CAPACITY     = "/sys/class/power_supply/BAT0/capacity"
BAT_ENERGY_NOW   = "/sys/class/power_supply/BAT0/energy_now"
BAT_ENERGY_FULL  = "/sys/class/power_supply/BAT0/energy_full"
BAT_CHARGE_LIMIT = "/sys/class/power_supply/BAT0/charge_control_end_threshold"
BAT_CYCLE_COUNT  = "/sys/class/power_supply/BAT0/cycle_count"
BAT_VOLTAGE_NOW  = "/sys/class/power_supply/BAT0/voltage_now"
PPT_PL1 = "/sys/devices/virtual/firmware-attributes/asus-armoury/attributes/ppt_pl1_spl/current_value"
PPT_PL2 = "/sys/devices/virtual/firmware-attributes/asus-armoury/attributes/ppt_pl2_sppt/current_value"
PPT_PL3 = "/sys/devices/virtual/firmware-attributes/asus-armoury/attributes/ppt_pl3_fppt/current_value"
CHARGE_MODE = "/sys/devices/virtual/firmware-attributes/asus-armoury/attributes/charge_mode/current_value"

# Alternative PPT paths via asus-nb-wmi (used as fallback for better compatibility)
PPT_NB_WMI_DIR = "/sys/devices/platform/asus-nb-wmi"
PPT_NB_PL1 = f"{PPT_NB_WMI_DIR}/ppt_pl1_spl"
PPT_NB_PL2 = f"{PPT_NB_WMI_DIR}/ppt_pl2_sppt"
PPT_NB_PL3 = f"{PPT_NB_WMI_DIR}/ppt_fppt"
PPT_NB_APU = f"{PPT_NB_WMI_DIR}/ppt_apu_sppt"
PPT_NB_PLATFORM = f"{PPT_NB_WMI_DIR}/ppt_platform_sppt"
THERMAL_POLICY_PATH = f"{PPT_NB_WMI_DIR}/throttle_thermal_policy"

PPT_RANGES = {
    "pl1": {"min": 28, "max": 80, "def": 60},
    "pl2": {"min": 32, "max": 92, "def": 75},
    "pl3": {"min": 45, "max": 93, "def": 86},
}


# ─── Helpers ─────────────────────────────────────────────────────────────────

def read_sysfs(path, default=None):
    """Read a sysfs file, return stripped string or default."""
    try:
        with open(path) as f:
            return f.read().strip()
    except (OSError, PermissionError):
        return default


def read_sysfs_int(path, default=0):
    """Read a sysfs file as int."""
    try:
        with open(path) as f:
            return int(f.read().strip())
    except (OSError, PermissionError, ValueError):
        return default


def write_sysfs(path, value):
    """Write to a sysfs file. Returns True on success."""
    try:
        with open(path, "w") as f:
            f.write(str(value))
        return True
    except (OSError, PermissionError) as e:
        print(f"  [ERR] write to {path}: {e}", file=sys.stderr)
        return False


def find_hwmon(driver_name):
    """Find a hwmon device by driver name."""
    base = Path("/sys/class/hwmon")
    if not base.exists():
        return None
    for entry in sorted(base.iterdir()):
        name_file = entry / "name"
        if name_file.exists():
            try:
                if name_file.read_text().strip() == driver_name:
                    return str(entry)
            except OSError:
                pass
    return None


def cpu_path(cpu_id, attr):
    return f"/sys/devices/system/cpu/cpu{cpu_id}/cpufreq/{attr}"


def get_num_cpus():
    count = 0
    while os.path.exists(cpu_path(count, "scaling_governor")):
        count += 1
    return count


def get_ram_info():
    """Parse /proc/meminfo into a dict."""
    info = {}
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if ":" in line:
                    key, val = line.split(":", 1)
                    val = val.strip().split()[0]  # drop "kB" suffix
                    info[key.strip()] = int(val)
    except OSError:
        pass
    return info


def get_mem_freq():
    """Try to get memory frequency from dmidecode or sysfs."""
    try:
        r = subprocess.run(["dmidecode", "-t", "memory"], capture_output=True, text=True, timeout=5)
        for line in r.stdout.split("\n"):
            if "Speed:" in line:
                val = line.split(":", 1)[1].strip()
                if val and "Unknown" not in val:
                    return val
    except Exception:
        pass

    # Try /sys/edac
    base = Path("/sys/devices/system/edac/mc")
    if base.exists():
        for p in base.iterdir():
            speed = read_sysfs(str(p / "speed_mhz"))
            if speed:
                return f"{speed} MHz"

    return None


def get_top_mem_procs(n=8):
    """Get top memory-consuming processes."""
    try:
        r = subprocess.run(
            ["ps", "--no-headers", "-eo", "pid,comm,rss", "--sort=-rss"],
            capture_output=True, text=True, timeout=3
        )
        procs = []
        for line in r.stdout.strip().split("\n")[:n]:
            line = line.strip()
            # Format: "  PID COMMAND        RSS"
            # PID is first field, RSS is last field, COMMAND is everything in between
            parts = line.split(None, 2)
            if len(parts) >= 3:
                try:
                    pid = int(parts[0])
                    comm = parts[1][:20]  # ps truncates comm to 15 chars, kept for safety
                    rss = int(parts[-1])
                    procs.append({
                        "pid": pid,
                        "name": comm,
                        "rss_kb": rss,
                        "rss_mb": round(rss / 1024, 1),
                    })
                except (ValueError, IndexError):
                    continue
        return procs
    except Exception:
        return []


def get_gpu_vram():
    """Try to get GPU VRAM usage from amdgpu PCI device."""
    # The amdgpu exposes VRAM info via PCI device sysfs, not hwmon
    vram_base = None
    for p in Path("/sys/devices/pci0000:00").rglob("mem_info_vram_used"):
        try:
            vram_base = p.parent
            break
        except OSError:
            pass
    if not vram_base:
        return None

    used = read_sysfs_int(str(vram_base / "mem_info_vram_used"), -1)
    total = read_sysfs_int(str(vram_base / "mem_info_vram_total"), -1)
    if used >= 0 and total > 0:
        return {
            "used_mb": round(used / (1024 * 1024), 1),
            "total_mb": round(total / (1024 * 1024), 1),
            "used_bytes": used,
            "total_bytes": total,
        }
    return None


# ─── Sensor Monitor ──────────────────────────────────────────────────────────

class SensorMonitor:
    """Thread-safe sensor data collector with RAPL power tracking."""

    def __init__(self):
        self.lock = threading.Lock()
        self.hwmon = {
            "k10temp": find_hwmon("k10temp") or "",
            "amdgpu": find_hwmon("amdgpu") or "",
            "asus_fan": find_hwmon("asus") or "",
            "asus_fan_curve": find_hwmon("asus_custom_fan_curve") or "",
        }
        self.max_energy = read_sysfs_int(RAPL_MAX_RANGE, 0)
        self.prev_energy = read_sysfs_int(RAPL_ENERGY, 0)
        self.prev_time = time.monotonic()
        self.first_sample = True
        self.last_data = {}

        # Determine if we have write access
        self.can_write = os.geteuid() == 0
        if not self.can_write:
            print("[WARN] Not running as root — control features will be read-only.")

    def _calc_rapl_power(self):
        """Calculate RAPL power from energy counter delta."""
        try:
            with open(RAPL_ENERGY) as f:
                energy = int(f.read().strip())
        except (OSError, ValueError):
            return 0.0

        now = time.monotonic()
        if self.first_sample:
            self.prev_energy = energy
            self.prev_time = now
            self.first_sample = False
            return 0.0

        delta_e = energy - self.prev_energy
        if delta_e < 0 and self.max_energy > 0:
            delta_e += self.max_energy

        delta_t = now - self.prev_time
        self.prev_energy = energy
        self.prev_time = now

        if delta_t <= 0:
            return 0.0
        return delta_e / (delta_t * 1_000_000)  # uJ / s → Watts

    def sample(self):
        """Take a complete sensor sample. Thread-safe."""
        # RAPL power
        pkg_power = self._calc_rapl_power()

        # GPU power
        gpu_pw = read_sysfs_int(f"{self.hwmon['amdgpu']}/power1_average", 0)
        gpu_power = gpu_pw / 1_000_000.0 if gpu_pw else 0.0

        # Temperatures
        cpu_temp_raw = read_sysfs_int(f"{self.hwmon['k10temp']}/temp1_input", 0)
        cpu_temp = cpu_temp_raw / 1000.0
        gpu_temp_raw = read_sysfs_int(f"{self.hwmon['amdgpu']}/temp1_input", 0)
        gpu_temp = gpu_temp_raw / 1000.0
        gpu_junc_raw = read_sysfs_int(f"{self.hwmon['amdgpu']}/temp2_input", 0)
        gpu_junc = gpu_junc_raw / 1000.0 if gpu_junc_raw else 0.0

        # Fans
        cpu_fan = read_sysfs_int(f"{self.hwmon['asus_fan']}/fan1_input", 0)
        gpu_fan = read_sysfs_int(f"{self.hwmon['asus_fan']}/fan2_input", 0)
        fan_mode_cpu = read_sysfs_int(f"{self.hwmon['asus_fan_curve']}/pwm1_enable", 0)
        fan_mode_gpu = read_sysfs_int(f"{self.hwmon['asus_fan_curve']}/pwm2_enable", 0)

        # Fan curves
        cpu_curve = []
        gpu_curve = []
        for i in range(1, 9):
            pfx1 = f"{self.hwmon['asus_fan_curve']}/pwm1_auto_point{i}"
            pfx2 = f"{self.hwmon['asus_fan_curve']}/pwm2_auto_point{i}"
            cpu_curve.append({
                "temp": read_sysfs_int(f"{pfx1}_temp", 0),
                "pwm": read_sysfs_int(f"{pfx1}_pwm", 0),
                "pct": round(read_sysfs_int(f"{pfx1}_pwm", 0) * 100 / 255),
            })
            gpu_curve.append({
                "temp": read_sysfs_int(f"{pfx2}_temp", 0),
                "pwm": read_sysfs_int(f"{pfx2}_pwm", 0),
                "pct": round(read_sysfs_int(f"{pfx2}_pwm", 0) * 100 / 255),
            })

        # CPU
        governor = read_sysfs(cpu_path(0, "scaling_governor"), "unknown")
        boost_val = read_sysfs_int(CPU_BOOST, -1)
        boost = boost_val == 1
        epp = read_sysfs(cpu_path(0, "energy_performance_preference"), "unknown")
        ncpus = get_num_cpus()
        total_freq = 0
        freq_count = 0
        core_freqs = []
        for i in range(min(ncpus, 32)):
            freq = read_sysfs_int(cpu_path(i, "scaling_cur_freq"), 0)
            if freq:
                total_freq += freq
                freq_count += 1
                core_freqs.append(round(freq / 1000))
        avg_freq = total_freq // freq_count // 1000 if freq_count > 0 else 0
        cpu_min_freq = read_sysfs_int(cpu_path(0, "cpuinfo_min_freq"), 0) // 1000
        cpu_max_freq = read_sysfs_int(cpu_path(0, "cpuinfo_max_freq"), 0) // 1000

        # PPT limits
        pl1 = read_sysfs_int(PPT_PL1, 0)
        pl2 = read_sysfs_int(PPT_PL2, 0)
        pl3 = read_sysfs_int(PPT_PL3, 0)

        # Battery
        bat_status = read_sysfs(BAT_STATUS, "Unknown")
        bat_capacity = read_sysfs_int(BAT_CAPACITY, 0)
        bat_power_raw = read_sysfs_int(BAT_POWER, 0)
        bat_power = bat_power_raw / 1_000_000.0
        bat_energy_now = read_sysfs_int(BAT_ENERGY_NOW, 0)
        bat_energy_full = read_sysfs_int(BAT_ENERGY_FULL, 0)
        bat_limit = read_sysfs_int(BAT_CHARGE_LIMIT, 100)
        bat_voltage = read_sysfs_int(BAT_VOLTAGE_NOW, 0) / 1_000_000.0
        bat_cycles = read_sysfs_int(BAT_CYCLE_COUNT, -1)
        charge_mode = read_sysfs_int(CHARGE_MODE, -1)
        bat_wh_now = bat_energy_now / 1_000_000.0
        bat_wh_full = bat_energy_full / 1_000_000.0
        if bat_power != 0 and bat_status in ("Discharging", "Charging"):
            if bat_status == "Discharging":
                est_minutes = (bat_wh_now / abs(bat_power) * 60) if abs(bat_power) > 0.01 else 0
            else:
                remaining = bat_wh_full - bat_wh_now
                est_minutes = (remaining / abs(bat_power) * 60) if abs(bat_power) > 0.01 else 0
        else:
            est_minutes = 0

        # Platform profile
        plat_prof = read_sysfs(PLATFORM_PROFILE, "unknown")
        thermal_policy = read_sysfs_int(THERMAL_POLICY, -1)

        # Memory
        mem = get_ram_info()
        ram_total = mem.get("MemTotal", 0)
        ram_avail = mem.get("MemAvailable", 0)
        ram_used = ram_total - ram_avail
        swap_total = mem.get("SwapTotal", 0)
        swap_free = mem.get("SwapFree", 0)
        swap_used = swap_total - swap_free
        mem_freq = get_mem_freq()
        vram = get_gpu_vram()
        top_procs = get_top_mem_procs(8)

        data = {
            "timestamp": time.time(),
            "can_write": self.can_write,

            # Power
            "package_power_w": round(pkg_power, 2),
            "gpu_power_w": round(gpu_power, 2),
            "battery_power_w": round(bat_power, 2),

            # Temps
            "cpu_temp_c": round(cpu_temp, 1),
            "gpu_temp_c": round(gpu_temp, 1),
            "gpu_junction_c": round(gpu_junc, 1),

            # Fans
            "cpu_fan_rpm": cpu_fan,
            "gpu_fan_rpm": gpu_fan,
            "cpu_fan_mode": "custom" if fan_mode_cpu == 1 else "auto",
            "gpu_fan_mode": "custom" if fan_mode_gpu == 1 else "auto",
            "cpu_fan_curve": cpu_curve,
            "gpu_fan_curve": gpu_curve,

            # CPU
            "governor": governor,
            "boost": boost,
            "epp": epp,
            "avg_freq_mhz": avg_freq,
            "cpu_min_freq_mhz": cpu_min_freq,
            "cpu_max_freq_mhz": cpu_max_freq,
            "core_freqs": core_freqs,
            "num_cores": ncpus,

            # PPT
            "ppt_pl1": pl1,
            "ppt_pl2": pl2,
            "ppt_pl3": pl3,
            "ppt_ranges": PPT_RANGES,

            # Battery
            "bat_status": bat_status,
            "bat_capacity": bat_capacity,
            "bat_wh_now": round(bat_wh_now, 2),
            "bat_wh_full": round(bat_wh_full, 2),
            "bat_voltage": round(bat_voltage, 2),
            "bat_cycles": bat_cycles,
            "bat_charge_limit": bat_limit,
            "bat_charge_mode": charge_mode,
            "bat_est_minutes": round(est_minutes, 1),

            # Platform
            "platform_profile": plat_prof,
            "thermal_policy": thermal_policy,

            # Memory
            "ram_total_kb": ram_total,
            "ram_used_kb": ram_used,
            "ram_avail_kb": ram_avail,
            "ram_total_gb": round(ram_total / (1024 * 1024), 2),
            "ram_used_gb": round(ram_used / (1024 * 1024), 2),
            "ram_pct": round(ram_used / ram_total * 100, 1) if ram_total > 0 else 0,
            "swap_total_kb": swap_total,
            "swap_used_kb": swap_used,
            "swap_pct": round(swap_used / swap_total * 100, 1) if swap_total > 0 else 0,
            "mem_freq": mem_freq,
            "vram": vram,
            "top_procs": top_procs,

            # Hardware paths discovered
            "hwmon_ok": all(self.hwmon.values()),
        }

        with self.lock:
            self.last_data = data

        return data

    def get_cached(self):
        """Return last sampled data without re-reading sensors."""
        with self.lock:
            return dict(self.last_data) if self.last_data else None


# ─── HTTP Request Handler ────────────────────────────────────────────────────

def _find_html():
    """Find the UI HTML file in various locations."""
    candidates = [
        Path(__file__).parent / "rogpower-ui.html",
        Path(__file__).parent / "index.html",
        Path("/usr/share/rogpower/index.html"),
        Path("/usr/local/share/rogpower/index.html"),
    ]
    for p in candidates:
        if p.exists():
            return p
    return None

HTML_PATH = _find_html()

INDEX_HTML = None

def get_index_html():
    global INDEX_HTML
    if INDEX_HTML is None:
        if HTML_PATH and HTML_PATH.exists():
            INDEX_HTML = HTML_PATH.read_bytes()
        else:
            INDEX_HTML = b"<h2>rogpower-ui.html not found. Check installation.</h2>"
    return INDEX_HTML


class RequestHandler(BaseHTTPRequestHandler):
    monitor = None  # set on the class before starting server

    def log_message(self, format, *args):
        pass  # suppress default request logging

    def _send_json(self, data, code=200):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", len(body))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, html_bytes, code=200):
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", len(html_bytes))
        self.end_headers()
        self.wfile.write(html_bytes)

    def _read_body(self):
        length = int(self.headers.get("Content-Length", 0))
        if length > 0:
            return json.loads(self.rfile.read(length))
        return {}

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"

        if path == "/" or path == "/index.html":
            self._send_html(get_index_html())
            return

        if path == "/api/status":
            data = self.monitor.sample()
            self._send_json(data)
            return

        if path == "/api/status/fast":
            # Return cached data without sampling
            data = self.monitor.get_cached()
            if data is None:
                data = self.monitor.sample()
            self._send_json(data)
            return

        if path == "/api/system/info":
            self._send_json({
                "hostname": socket.gethostname(),
                "kernel": read_sysfs("/proc/sys/kernel/osrelease", "unknown"),
                "can_write": self.monitor.can_write,
                "hwmon_ok": all(self.monitor.hwmon.values()),
                "hwmon": self.monitor.hwmon,
            })
            return

        self.send_error(404, "Not Found")

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"

        if not self.monitor.can_write:
            self._send_json({"ok": False, "error": "Not running as root — write access required"}, 403)
            return

        body = self._read_body()

        # ── PPT Control ──
        if path == "/api/ppt/set":
            pl1 = body.get("pl1")
            pl2 = body.get("pl2")
            pl3 = body.get("pl3")
            ok = True
            errors = []

            if pl1 is not None:
                if PPT_RANGES["pl1"]["min"] <= pl1 <= PPT_RANGES["pl1"]["max"]:
                    # Write to firmware-attributes (primary interface)
                    ok &= write_sysfs(PPT_PL1, pl1)
                    # Also write to asus-nb-wmi path for redundancy
                    if os.path.exists(PPT_NB_PL1):
                        write_sysfs(PPT_NB_PL1, pl1)
                else:
                    errors.append(f"PL1 {pl1} out of range")
                    ok = False
            if pl2 is not None:
                if PPT_RANGES["pl2"]["min"] <= pl2 <= PPT_RANGES["pl2"]["max"]:
                    ok &= write_sysfs(PPT_PL2, pl2)
                    if os.path.exists(PPT_NB_PL2):
                        write_sysfs(PPT_NB_PL2, pl2)
                else:
                    errors.append(f"PL2 {pl2} out of range")
                    ok = False
            if pl3 is not None:
                if PPT_RANGES["pl3"]["min"] <= pl3 <= PPT_RANGES["pl3"]["max"]:
                    ok &= write_sysfs(PPT_PL3, pl3)
                    if os.path.exists(PPT_NB_PL3):
                        write_sysfs(PPT_NB_PL3, pl3)
                else:
                    errors.append(f"PL3 {pl3} out of range")
                    ok = False

            # Small delay for EC to process
            time.sleep(0.1)

            # Readback verification from firmware-attributes
            r_pl1 = read_sysfs_int(PPT_PL1)
            r_pl2 = read_sysfs_int(PPT_PL2)
            r_pl3 = read_sysfs_int(PPT_PL3)

            # Verify that values were actually applied
            if pl1 is not None and r_pl1 != pl1:
                # Try asus-nb-wmi path as fallback
                if os.path.exists(PPT_NB_PL1):
                    write_sysfs(PPT_NB_PL1, pl1)
                    time.sleep(0.1)
                    r_pl1 = read_sysfs_int(PPT_PL1)
            if pl2 is not None and r_pl2 != pl2:
                if os.path.exists(PPT_NB_PL2):
                    write_sysfs(PPT_NB_PL2, pl2)
                    time.sleep(0.1)
                    r_pl2 = read_sysfs_int(PPT_PL2)
            if pl3 is not None and r_pl3 != pl3:
                if os.path.exists(PPT_NB_PL3):
                    write_sysfs(PPT_NB_PL3, pl3)
                    time.sleep(0.1)
                    r_pl3 = read_sysfs_int(PPT_PL3)

            self._send_json({
                "ok": ok,
                "errors": errors,
                "current": {"pl1": r_pl1, "pl2": r_pl2, "pl3": r_pl3},
            })
            return

        if path == "/api/ppt/reset":
            write_sysfs(PPT_PL1, PPT_RANGES["pl1"]["def"])
            write_sysfs(PPT_PL2, PPT_RANGES["pl2"]["def"])
            write_sysfs(PPT_PL3, PPT_RANGES["pl3"]["def"])
            # Also write to asus-nb-wmi paths
            if os.path.exists(PPT_NB_PL1):
                write_sysfs(PPT_NB_PL1, PPT_RANGES["pl1"]["def"])
            if os.path.exists(PPT_NB_PL2):
                write_sysfs(PPT_NB_PL2, PPT_RANGES["pl2"]["def"])
            if os.path.exists(PPT_NB_PL3):
                write_sysfs(PPT_NB_PL3, PPT_RANGES["pl3"]["def"])
            time.sleep(0.1)
            self._send_json({
                "ok": True,
                "current": {
                    "pl1": read_sysfs_int(PPT_PL1, PPT_RANGES["pl1"]["def"]),
                    "pl2": read_sysfs_int(PPT_PL2, PPT_RANGES["pl2"]["def"]),
                    "pl3": read_sysfs_int(PPT_PL3, PPT_RANGES["pl3"]["def"]),
                }
            })
            return

        # ── Fan Control ──
        if path == "/api/fan/mode":
            target = body.get("target", "cpu")  # cpu | gpu | both
            mode = body.get("mode", "auto")     # auto | custom
            fan_id_map = {"cpu": 1, "gpu": 2, "both": None}
            fan_id = fan_id_map.get(target)
            ok = True

            if fan_id is not None:
                val = 1 if mode == "custom" else 2
                ok = write_sysfs(
                    f"{self.monitor.hwmon['asus_fan_curve']}/pwm{fan_id}_enable", val
                )
            else:
                val = 1 if mode == "custom" else 2
                ok &= write_sysfs(f"{self.monitor.hwmon['asus_fan_curve']}/pwm1_enable", val)
                ok &= write_sysfs(f"{self.monitor.hwmon['asus_fan_curve']}/pwm2_enable", val)

            self._send_json({"ok": ok})
            return

        if path == "/api/fan/curve":
            target = body.get("target", "cpu")  # cpu | gpu
            points = body.get("points", [])     # [{temp, pwm}, ...] - 8 points
            fan_id = 1 if target == "cpu" else 2
            ok = True
            prefix = f"{self.monitor.hwmon['asus_fan_curve']}/pwm{fan_id}_auto_point"

            for i, pt in enumerate(points[:8]):
                idx = i + 1
                ok &= write_sysfs(f"{prefix}{idx}_temp", int(pt["temp"]))
                ok &= write_sysfs(f"{prefix}{idx}_pwm", int(pt["pwm"]))

            # Enable custom mode
            if ok:
                write_sysfs(f"{self.monitor.hwmon['asus_fan_curve']}/pwm{fan_id}_enable", 1)

            self._send_json({"ok": ok})
            return

        if path == "/api/fan/pwm":
            # Direct PWM control by scaling the fan curve proportionally.
            # The ASUS WMI driver doesn't expose a direct pwm1 sysfs file,
            # so we scale all curve points to cap at the requested PWM value.
            target = body.get("target", "cpu")
            pwm = int(body.get("pwm", 0))
            fan_id = 1 if target == "cpu" else 2
            prefix = f"{self.monitor.hwmon['asus_fan_curve']}/pwm{fan_id}_auto_point"

            # Read current curve points
            curve = []
            max_pwm = 0
            for i in range(1, 9):
                t = read_sysfs_int(f"{prefix}{i}_temp", 0)
                p = read_sysfs_int(f"{prefix}{i}_pwm", 0)
                curve.append((t, p))
                if p > max_pwm:
                    max_pwm = p

            if max_pwm == 0:
                max_pwm = 255

            # Scale all curve points proportionally
            scale = pwm / max_pwm if max_pwm > 0 else 1.0
            ok = True
            for i, (temp, old_pwm) in enumerate(curve):
                new_pwm = min(255, max(0, int(old_pwm * scale)))
                idx = i + 1
                ok &= write_sysfs(f"{prefix}{idx}_pwm", new_pwm)

            # Enable custom mode so the curve takes effect
            if ok:
                write_sysfs(
                    f"{self.monitor.hwmon['asus_fan_curve']}/pwm{fan_id}_enable", 1
                )

            self._send_json({"ok": ok})
            return

        # ── CPU Control ──
        if path == "/api/cpu/governor":
            gov = body.get("governor", "powersave")
            ok = True
            for i in range(get_num_cpus()):
                ok &= write_sysfs(cpu_path(i, "scaling_governor"), gov)
            self._send_json({"ok": ok})
            return

        if path == "/api/cpu/boost":
            enabled = body.get("enabled", True)
            ok = write_sysfs(CPU_BOOST, 1 if enabled else 0)
            self._send_json({"ok": ok})
            return

        if path == "/api/cpu/epp":
            epp = body.get("epp", "balance_power")
            ok = True
            for i in range(get_num_cpus()):
                ok &= write_sysfs(cpu_path(i, "energy_performance_preference"), epp)
            self._send_json({"ok": ok})
            return

        # ── Profile ──
        if path == "/api/profile/apply":
            name = body.get("name", "balanced")
            # Apply via the C++ binary if available
            bin_path = Path(__file__).parent / "rogpower"
            if bin_path.exists():
                r = subprocess.run(
                    [str(bin_path), "profile", "apply", name],
                    capture_output=True, text=True, timeout=10
                )
                self._send_json({"ok": r.returncode == 0, "output": r.stdout, "error": r.stderr})
            else:
                self._send_json({"ok": False, "error": "rogpower binary not found"})
            return

        # ── Battery ──
        if path == "/api/battery/limit":
            pct = body.get("percent", 100)
            if 60 <= pct <= 100:
                ok = write_sysfs(BAT_CHARGE_LIMIT, pct)
                self._send_json({"ok": ok})
            else:
                self._send_json({"ok": False, "error": "Limit must be 60-100"})
            return

        if path == "/api/battery/mode":
            mode = body.get("mode", 0)
            if mode in (0, 1, 2):
                ok = write_sysfs(CHARGE_MODE, mode)
                self._send_json({"ok": ok})
            else:
                self._send_json({"ok": False, "error": "Mode must be 0, 1, or 2"})
            return

        # ── Platform Profile ──
        if path == "/api/platform/profile":
            prof = body.get("profile", "balanced")
            ok = write_sysfs(PLATFORM_PROFILE, prof)
            self._send_json({"ok": ok})
            return

        if path == "/api/platform/thermal":
            policy = body.get("policy", 0)
            if policy in (0, 1, 2):
                ok = write_sysfs(THERMAL_POLICY, policy)
                self._send_json({"ok": ok})
            else:
                self._send_json({"ok": False, "error": "Policy must be 0 (balanced), 1 (turbo), or 2 (silent)"})
            return

        self.send_error(404, f"Unknown endpoint: {path}")


# ─── Main ────────────────────────────────────────────────────────────────────

def start_server(host="0.0.0.0", port=8080):
    monitor = SensorMonitor()

    # Take initial sample
    print("Taking initial sensor sample...")
    monitor.sample()
    time.sleep(0.3)
    monitor.sample()

    # Set monitor as class variable on handler
    RequestHandler.monitor = monitor
    server = HTTPServer((host, port), RequestHandler)
    server.timeout = 1

    print()
    print("═" * 60)
    print("  ROG Flow X Power Control — Web Monitoring Server")
    print(f"  Listening on: http://localhost:{port}")
    print(f"  Root access:  {'YES' if monitor.can_write else 'NO (read-only)'}")
    print(f"  Hardware:     {'All OK' if all(monitor.hwmon.values()) else 'Partial'}")
    if not all(monitor.hwmon.values()):
        for k, v in monitor.hwmon.items():
            status = "✓" if v else "✗"
            print(f"    {status} {k}: {v or 'not found'}")
    print("═" * 60)
    print()
    print("Press Ctrl+C to stop.")
    print()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
        server.shutdown()


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="ROG Flow X Power Control Web Server")
    ap.add_argument("--port", type=int, default=8080, help="HTTP port (default: 8080)")
    ap.add_argument("--host", default="0.0.0.0", help="Bind address (default: 0.0.0.0)")
    args = ap.parse_args()
    start_server(host=args.host, port=args.port)

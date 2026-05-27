#!/usr/bin/env python3
"""
ROG Flow X Power Control — System Tray App
AMD AI Max 395 (Strix Halo)

Left-click tray icon: toggle popup panel with live stats & controls
Right-click tray icon: quick-action menu

Requires: python3-gi gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1

Usage:
    sudo python3 rogpower-tray.py
"""

import os
import sys

# Force X11 backend — AppIndicator uses XWayland anyway, and on Wayland
# Gtk.Window.move() is a no-op, causing the popup to appear at the
# top-left corner instead of near the tray icon.
os.environ['GDK_BACKEND'] = 'x11'

import time
import json
import struct
import socket
import signal
import threading
import subprocess
from pathlib import Path

import gi
gi.require_version("Gtk", "3.0")
try:
    gi.require_version("AyatanaAppIndicator3", "0.1")
    from gi.repository import AyatanaAppIndicator3
except (ValueError, ImportError):
    try:
        gi.require_version("AppIndicator3", "0.1")
        from gi.repository import AppIndicator3 as AyatanaAppIndicator3
    except (ValueError, ImportError):
        print("ERROR: No appindicator library found. Install:", file=sys.stderr)
        print("  sudo apt install gir1.2-ayatanaappindicator3-0.1", file=sys.stderr)
        sys.exit(1)
from gi.repository import Gtk, Gdk, GLib, Pango

# ─── Sysfs Paths ────────────────────────────────────────────────────────────────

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
BAT_VOLTAGE_NOW  = "/sys/class/power_supply/BAT0/voltage_now"
PPT_PL1 = "/sys/devices/virtual/firmware-attributes/asus-armoury/attributes/ppt_pl1_spl/current_value"
PPT_PL2 = "/sys/devices/virtual/firmware-attributes/asus-armoury/attributes/ppt_pl2_sppt/current_value"
PPT_PL3 = "/sys/devices/virtual/firmware-attributes/asus-armoury/attributes/ppt_pl3_fppt/current_value"
CHARGE_MODE = "/sys/devices/virtual/firmware-attributes/asus-armoury/attributes/charge_mode/current_value"

PPT_RANGES = {
    "pl1": {"min": 28, "max": 80, "def": 60},
    "pl2": {"min": 32, "max": 92, "def": 75},
    "pl3": {"min": 45, "max": 93, "def": 86},
}

ICON_NAMES = [
    "rogpower-tray",
    "computer-symbolic",
    "system-run-symbolic",
    "input-gaming-symbolic",
    "preferences-system-symbolic",
]

BIN_PATH = Path(__file__).parent / "rogpower"


# ─── Helpers ─────────────────────────────────────────────────────────────────────

def read_sysfs(path, default=None):
    try:
        with open(path) as f:
            return f.read().strip()
    except (OSError, PermissionError):
        return default


def read_sysfs_int(path, default=0):
    try:
        with open(path) as f:
            return int(f.read().strip())
    except (OSError, PermissionError, ValueError):
        return default


def write_sysfs(path, value):
    try:
        with open(path, "w") as f:
            f.write(str(value))
        return True
    except (OSError, PermissionError) as e:
        print(f"  [ERR] write to {path}: {e}", file=sys.stderr)
        return False


def find_hwmon(driver_name):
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
    info = {}
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if ":" in line:
                    key, val = line.split(":", 1)
                    val = val.strip().split()[0]
                    info[key.strip()] = int(val)
    except OSError:
        pass
    return info


# ─── Sensor Monitor ──────────────────────────────────────────────────────────────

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
        self.can_write = os.geteuid() == 0
        if not self.can_write:
            print("[WARN] Not running as root — control features will be read-only.")

    def _calc_rapl_power(self):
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
        return delta_e / (delta_t * 1_000_000)

    def sample(self):
        pkg_power = self._calc_rapl_power()

        gpu_pw = read_sysfs_int(f"{self.hwmon['amdgpu']}/power1_average", 0)
        gpu_power = gpu_pw / 1_000_000.0 if gpu_pw else 0.0

        cpu_temp_raw = read_sysfs_int(f"{self.hwmon['k10temp']}/temp1_input", 0)
        cpu_temp = cpu_temp_raw / 1000.0
        gpu_temp_raw = read_sysfs_int(f"{self.hwmon['amdgpu']}/temp1_input", 0)
        gpu_temp = gpu_temp_raw / 1000.0
        gpu_junc_raw = read_sysfs_int(f"{self.hwmon['amdgpu']}/temp2_input", 0)
        gpu_junc = gpu_junc_raw / 1000.0 if gpu_junc_raw else 0.0

        cpu_fan = read_sysfs_int(f"{self.hwmon['asus_fan']}/fan1_input", 0)
        gpu_fan = read_sysfs_int(f"{self.hwmon['asus_fan']}/fan2_input", 0)
        fan_mode_cpu = read_sysfs_int(f"{self.hwmon['asus_fan_curve']}/pwm1_enable", 0)
        fan_mode_gpu = read_sysfs_int(f"{self.hwmon['asus_fan_curve']}/pwm2_enable", 0)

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

        governor = read_sysfs(cpu_path(0, "scaling_governor"), "unknown")
        boost_val = read_sysfs_int(CPU_BOOST, -1)
        boost = boost_val == 1
        epp = read_sysfs(cpu_path(0, "energy_performance_preference"), "unknown")
        ncpus = get_num_cpus()
        total_freq = 0
        freq_count = 0
        for i in range(min(ncpus, 32)):
            freq = read_sysfs_int(cpu_path(i, "scaling_cur_freq"), 0)
            if freq:
                total_freq += freq
                freq_count += 1
        avg_freq = total_freq // freq_count // 1000 if freq_count > 0 else 0
        cpu_max_freq = read_sysfs_int(cpu_path(0, "cpuinfo_max_freq"), 0) // 1000

        pl1 = read_sysfs_int(PPT_PL1, 0)
        pl2 = read_sysfs_int(PPT_PL2, 0)
        pl3 = read_sysfs_int(PPT_PL3, 0)

        bat_status = read_sysfs(BAT_STATUS, "Unknown")
        bat_capacity = read_sysfs_int(BAT_CAPACITY, 0)
        bat_power_raw = read_sysfs_int(BAT_POWER, 0)
        bat_power = bat_power_raw / 1_000_000.0
        bat_energy_now = read_sysfs_int(BAT_ENERGY_NOW, 0)
        bat_energy_full = read_sysfs_int(BAT_ENERGY_FULL, 0)
        bat_voltage = read_sysfs_int(BAT_VOLTAGE_NOW, 0) / 1_000_000.0
        bat_limit = read_sysfs_int(BAT_CHARGE_LIMIT, 100)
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

        plat_prof = read_sysfs(PLATFORM_PROFILE, "unknown")
        thermal_policy = read_sysfs_int(THERMAL_POLICY, -1)

        mem = get_ram_info()
        ram_total = mem.get("MemTotal", 0)
        ram_avail = mem.get("MemAvailable", 0)
        ram_used = ram_total - ram_avail

        data = {
            "timestamp": time.time(),
            "can_write": self.can_write,
            "hwmon_ok": all(self.hwmon.values()),

            "package_power_w": round(pkg_power, 2),
            "gpu_power_w": round(gpu_power, 2),
            "battery_power_w": round(bat_power, 2),

            "cpu_temp_c": round(cpu_temp, 1),
            "gpu_temp_c": round(gpu_temp, 1),
            "gpu_junction_c": round(gpu_junc, 1),

            "cpu_fan_rpm": cpu_fan,
            "gpu_fan_rpm": gpu_fan,
            "cpu_fan_mode": "custom" if fan_mode_cpu == 1 else "auto",
            "gpu_fan_mode": "custom" if fan_mode_gpu == 1 else "auto",
            "cpu_fan_curve": cpu_curve,
            "gpu_fan_curve": gpu_curve,

            "governor": governor,
            "boost": boost,
            "epp": epp,
            "avg_freq_mhz": avg_freq,
            "cpu_max_freq_mhz": cpu_max_freq,
            "num_cores": ncpus,

            "ppt_pl1": pl1,
            "ppt_pl2": pl2,
            "ppt_pl3": pl3,

            "bat_status": bat_status,
            "bat_capacity": bat_capacity,
            "bat_voltage": round(bat_voltage, 2),
            "bat_charge_limit": bat_limit,
            "bat_charge_mode": charge_mode,
            "bat_est_minutes": round(est_minutes, 1),

            "platform_profile": plat_prof,
            "thermal_policy": thermal_policy,

            "ram_total_gb": round(ram_total / (1024 * 1024), 2),
            "ram_used_gb": round(ram_used / (1024 * 1024), 2),
            "ram_pct": round(ram_used / ram_total * 100, 1) if ram_total > 0 else 0,
        }

        with self.lock:
            self.last_data = data

        return data

    def get_cached(self):
        with self.lock:
            return dict(self.last_data) if self.last_data else None


# ─── CSS Theme ───────────────────────────────────────────────────────────────────

CSS = """
.rog-popup {
    background-color: #141419;
    color: #c8c8d0;
    font-family: 'Segoe UI', 'SF Pro Display', 'Helvetica Neue', sans-serif;
}

.header-box {
    background-color: #0a0a0f;
    border-bottom: 2px solid #e63946;
    padding: 10px 14px;
}

.header-title {
    font-size: 15px;
    font-weight: 900;
    letter-spacing: 1px;
    color: #ffffff;
}

.header-sub {
    font-size: 10px;
    color: #888888;
}

.section-label {
    font-size: 9px;
    font-weight: 700;
    letter-spacing: 1.5px;
    color: #888888;
    margin-top: 10px;
    margin-bottom: 4px;
    margin-left: 12px;
}

.stat-grid {
    padding: 6px 12px;
    background-color: transparent;
}

.stat-box {
    background-color: #1a1a22;
    border: 1px solid #2a2a35;
    border-radius: 6px;
    padding: 8px 10px;
}

.stat-label {
    font-size: 9px;
    letter-spacing: 1px;
    color: #888888;
}

.stat-value {
    font-size: 18px;
    font-weight: 700;
    font-family: monospace;
    color: #ffffff;
}

.stat-sub {
    font-size: 9px;
    color: #666666;
}

.progress-bar-bg {
    background-color: #2a2a35;
    border-radius: 3px;
}

.progress-bar-fill {
    background-color: #1e90ff;
    border-radius: 3px;
}

.btn-row {
    padding: 6px 12px;
}

.roster-btn {
    padding: 6px 12px;
    border: 1px solid #2a2a35;
    border-radius: 4px;
    background-color: #1a1a22;
    color: #c8c8d0;
    font-size: 11px;
    font-weight: 600;
}

.roster-btn:hover {
    border-color: #e63946;
    color: #ffffff;
}

.roster-btn.active {
    background-color: #e63946;
    border-color: #e63946;
    color: #ffffff;
}

.roster-btn.silent {
    background-color: #2ed573;
    border-color: #2ed573;
    color: #000;
}

.roster-btn.turbo {
    background-color: #ff4757;
    border-color: #ff4757;
    color: #fff;
}

.fan-slider-row {
    padding: 4px 12px;
}

.fan-slider-label {
    font-size: 10px;
    color: #888888;
    margin-right: 8px;
}

.fan-slider-value {
    font-size: 11px;
    font-weight: 700;
    color: #e63946;
    font-family: monospace;
}

.status-indicator {
    font-size: 9px;
    color: #2ed573;
    margin-left: 4px;
}

.bottom-bar {
    background-color: #0a0a0f;
    border-top: 1px solid #2a2a35;
    padding: 6px 12px;
}

.bottom-btn {
    padding: 5px 10px;
    border: none;
    border-radius: 3px;
    background-color: transparent;
    color: #888888;
    font-size: 10px;
}

.bottom-btn:hover {
    color: #ffffff;
    background-color: #1a1a22;
}

.color-green { color: #2ed573; }
.color-yellow { color: #ffa502; }
.color-orange { color: #ff6348; }
.color-red { color: #ff4757; }
.color-accent { color: #e63946; }
.color-cyan { color: #1e90ff; }
"""


def temp_class(c):
    if c > 90: return "color-red"
    if c > 75: return "color-orange"
    if c > 60: return "color-yellow"
    return "color-green"


# ─── Popup Window ────────────────────────────────────────────────────────────────

class RogPopup(Gtk.Window):
    def __init__(self, app):
        super().__init__(type=Gtk.WindowType.POPUP)
        self.app = app
        self.set_name("rog-popup")
        self.set_default_size(320, 520)
        self.set_resizable(False)
        self.set_decorated(False)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_keep_above(True)

        # Styling
        style_ctx = self.get_style_context()
        style_ctx.add_class("rog-popup")

        screen = Gdk.Screen.get_default()
        css_provider = Gtk.CssProvider()
        css_provider.load_from_data(CSS.encode())
        Gtk.StyleContext.add_provider_for_screen(
            screen, css_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        self.connect("focus-out-event", self._on_focus_out)

        # Slider hold-off: prevent backend data from overwriting the slider
        # while the user is interacting with it. We set this flag on ANY
        # interaction start (button-press, scroll, key press on slider) and
        # clear it after a short idle period with no interaction.
        self._slider_holdoff = False
        self._slider_holdoff_timer = 0
        # When True, value-changed is from programmatic set_value(), not user.
        self._slider_programmatic = False

        # ── Build UI ──
        self.main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add(self.main_box)

        self._build_header()
        self._build_stats()
        self._build_separator()
        self._build_memory()
        self._build_separator()
        self._build_fan_control()
        self._build_separator()
        self._build_profiles()
        self._build_separator()
        self._build_bottom()

        # Do NOT call show_all() here — the popup starts hidden.
        # It is shown only when the user clicks the tray icon.

    # ── Header ──
    def _build_header(self):
        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        hdr_ctx = hdr.get_style_context()
        hdr_ctx.add_class("header-box")

        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        title = Gtk.Label()
        title.set_markup('<span font_weight="900" letter_spacing="1024" foreground="#ffffff">ROG<span foreground="#ff4757">FLOW</span>X</span>')
        title.set_halign(Gtk.Align.START)
        left.pack_start(title, False, False, 0)

        self.subtitle = Gtk.Label(label="Connecting...")
        self.subtitle.get_style_context().add_class("header-sub")
        self.subtitle.set_halign(Gtk.Align.START)
        left.pack_start(self.subtitle, False, False, 0)

        hdr.pack_start(left, True, True, 0)

        # Connection dot
        self.dot = Gtk.Label(label="●")
        self.dot.get_style_context().add_class("status-indicator")
        hdr.pack_end(self.dot, False, False, 8)

        self.main_box.pack_start(hdr, False, False, 0)

    # ── Stats Grid ──
    def _build_stats(self):
        grid = Gtk.Grid()
        grid.set_column_spacing(6)
        grid.set_row_spacing(4)
        grid.set_margin_start(10)
        grid.set_margin_end(10)
        grid.set_margin_top(8)
        grid.set_margin_bottom(4)

        columns = 3
        self.stat_widgets = {}

        labels = [
            ("CPU", "cpu_temp_c", "°C", lambda d: temp_class(d["cpu_temp_c"])),
            ("GPU", "gpu_temp_c", "°C", lambda d: temp_class(d["gpu_temp_c"])),
            ("CPU Fan", "cpu_fan_rpm", "RPM", lambda d: ""),
            ("GPU Fan", "gpu_fan_rpm", "RPM", lambda d: ""),
            ("Package", "package_power_w", "W", lambda d: "color-accent"),
            ("GPU Pwr", "gpu_power_w", "W", lambda d: "color-cyan"),
            ("Battery", "bat_capacity", "%", lambda d: "color-green" if d["bat_capacity"] > 20 else "color-red"),
            ("CPU Freq", "avg_freq_mhz", "MHz", lambda d: ""),
            ("Profile", "platform_profile", "", lambda d: ""),
        ]

        for idx, (label, key, unit, color_fn) in enumerate(labels):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            box_ctx = box.get_style_context()
            box_ctx.add_class("stat-box")
            box.set_size_request(95, 56)

            lbl = Gtk.Label(label=label)
            lbl.get_style_context().add_class("stat-label")
            lbl.set_halign(Gtk.Align.START)
            box.pack_start(lbl, False, False, 0)

            val = Gtk.Label(label="--")
            val.get_style_context().add_class("stat-value")
            val.set_halign(Gtk.Align.START)
            box.pack_start(val, False, False, 0)

            sub = Gtk.Label(label=unit)
            sub.get_style_context().add_class("stat-sub")
            sub.set_halign(Gtk.Align.START)
            box.pack_start(sub, False, False, 0)

            row = idx // columns
            col = idx % columns
            grid.attach(box, col, row, 1, 1)

            self.stat_widgets[key] = {"value": val, "sub": sub, "unit": unit, "color_fn": color_fn}

        self.main_box.pack_start(grid, False, False, 0)

    # ── Memory Bar ──
    def _build_memory(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.set_margin_start(12)
        box.set_margin_end(12)
        box.set_margin_top(6)
        box.set_margin_bottom(6)

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        lbl = Gtk.Label(label="RAM")
        lbl.get_style_context().add_class("stat-label")
        header.pack_start(lbl, False, False, 0)
        self.ram_label = Gtk.Label(label="--")
        self.ram_label.get_style_context().add_class("stat-sub")
        self.ram_label.set_halign(Gtk.Align.END)
        header.pack_end(self.ram_label, False, False, 0)
        box.pack_start(header, False, False, 0)

        self.ram_bar = Gtk.ProgressBar()
        self.ram_bar.set_size_request(-1, 8)
        box.pack_start(self.ram_bar, False, False, 0)

        self.main_box.pack_start(box, False, False, 0)

    # ── Fan Control ──
    def _build_fan_control(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_margin_start(12)
        box.set_margin_end(12)
        box.set_margin_top(6)
        box.set_margin_bottom(6)

        lbl = Gtk.Label(label="Fan Control")
        lbl.get_style_context().add_class("section-label")
        lbl.set_halign(Gtk.Align.START)
        box.pack_start(lbl, False, False, 0)

        # Fan target selector
        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.btn_fan_cpu = Gtk.Button(label="CPU Fan")
        self.btn_fan_cpu.get_style_context().add_class("roster-btn")
        self.btn_fan_cpu.get_style_context().add_class("active")
        self.btn_fan_cpu.connect("clicked", lambda b: self._switch_fan_target("cpu"))
        btn_box.pack_start(self.btn_fan_cpu, False, False, 0)

        self.btn_fan_gpu = Gtk.Button(label="GPU Fan")
        self.btn_fan_gpu.get_style_context().add_class("roster-btn")
        self.btn_fan_gpu.connect("clicked", lambda b: self._switch_fan_target("gpu"))
        btn_box.pack_start(self.btn_fan_gpu, False, False, 0)

        # Auto/Custom toggle
        self.btn_fan_mode = Gtk.Button(label="Auto")
        self.btn_fan_mode.get_style_context().add_class("roster-btn")
        self.btn_fan_mode.connect("clicked", self._toggle_fan_mode)
        btn_box.pack_end(self.btn_fan_mode, False, False, 0)

        box.pack_start(btn_box, False, False, 0)

        # PWM slider
        slider_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        slider_row.get_style_context().add_class("fan-slider-row")

        pwm_lbl = Gtk.Label(label="PWM")
        pwm_lbl.get_style_context().add_class("fan-slider-label")
        slider_row.pack_start(pwm_lbl, False, False, 0)

        adj = Gtk.Adjustment(value=128, lower=0, upper=255, step_increment=5, page_increment=20, page_size=0)
        self.fan_pwm_slider = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, adjustment=adj)
        self.fan_pwm_slider.set_digits(0)
        self.fan_pwm_slider.set_draw_value(False)
        self.fan_pwm_slider.set_size_request(160, -1)
        self.fan_pwm_slider.connect("value-changed", self._on_pwm_slider)
        # Intercept ALL interactions to set holdoff, preventing backend
        # data from fighting the user's slider position.
        self.fan_pwm_slider.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK |
            Gdk.EventMask.BUTTON_RELEASE_MASK |
            Gdk.EventMask.SCROLL_MASK |
            Gdk.EventMask.KEY_PRESS_MASK
        )
        self.fan_pwm_slider.connect("button-press-event", self._on_slider_interact)
        self.fan_pwm_slider.connect("button-release-event", self._on_slider_interact_end)
        self.fan_pwm_slider.connect("scroll-event", self._on_slider_interact)
        self.fan_pwm_slider.connect("key-press-event", self._on_slider_interact)
        slider_row.pack_start(self.fan_pwm_slider, True, True, 0)

        self.fan_pwm_value = Gtk.Label(label="128")
        self.fan_pwm_value.get_style_context().add_class("fan-slider-value")
        slider_row.pack_start(self.fan_pwm_value, False, False, 0)

        self.btn_apply_pwm = Gtk.Button(label="Apply")
        self.btn_apply_pwm.get_style_context().add_class("roster-btn")
        self.btn_apply_pwm.connect("clicked", self._apply_fan_pwm)
        slider_row.pack_start(self.btn_apply_pwm, False, False, 0)

        box.pack_start(slider_row, False, False, 0)

        self.fan_info_label = Gtk.Label(label="CPU Fan: -- RPM  |  Auto")
        self.fan_info_label.get_style_context().add_class("stat-sub")
        self.fan_info_label.set_halign(Gtk.Align.START)
        self.fan_info_label.set_margin_start(4)
        box.pack_start(self.fan_info_label, False, False, 0)

        self.main_box.pack_start(box, False, False, 0)

    # ── Profile Buttons ──
    def _build_profiles(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_margin_start(12)
        box.set_margin_end(12)
        box.set_margin_top(6)
        box.set_margin_bottom(6)

        lbl = Gtk.Label(label="Power Profile")
        lbl.get_style_context().add_class("section-label")
        lbl.set_halign(Gtk.Align.START)
        box.pack_start(lbl, False, False, 0)

        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        btn_box.set_homogeneous(True)

        profiles = [
            ("silent", "Silent", "silent"),
            ("balanced", "Balanced", "active"),
            ("performance", "Perf", None),
            ("turbo", "Turbo", "turbo"),
        ]

        self.profile_buttons = {}
        for key, label, extra_class in profiles:
            btn = Gtk.Button(label=label)
            ctx = btn.get_style_context()
            ctx.add_class("roster-btn")
            if extra_class:
                ctx.add_class(extra_class)
            btn.connect("clicked", lambda b, k=key: self.app.set_profile(k))
            btn_box.pack_start(btn, True, True, 0)
            self.profile_buttons[key] = btn

        box.pack_start(btn_box, False, False, 0)

        self.main_box.pack_start(box, False, False, 0)

    # ── Bottom Bar ──
    def _build_bottom(self):
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        bar_ctx = bar.get_style_context()
        bar_ctx.add_class("bottom-bar")

        web_btn = Gtk.Button(label="Open Web UI")
        web_btn.get_style_context().add_class("bottom-btn")
        web_btn.connect("clicked", self._open_web_ui)
        bar.pack_start(web_btn, False, False, 0)

        self.clock_lbl = Gtk.Label(label="--:--")
        self.clock_lbl.get_style_context().add_class("stat-sub")
        bar.pack_end(self.clock_lbl, False, False, 4)

        quit_btn = Gtk.Button(label="Quit")
        quit_btn.get_style_context().add_class("bottom-btn")
        quit_btn.connect("clicked", lambda b: Gtk.main_quit())
        bar.pack_end(quit_btn, False, False, 0)

        self.main_box.pack_start(bar, False, False, 0)

    # ── Separator ──
    def _build_separator(self):
        sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        sep.set_margin_top(2)
        sep.set_margin_bottom(2)
        sep.get_style_context().add_class("separator")
        self.main_box.pack_start(sep, False, False, 0)

    # ── Fan Target ──
    def _switch_fan_target(self, target):
        self.app.fan_target = target
        is_cpu = target == "cpu"
        ctx_cpu = self.btn_fan_cpu.get_style_context()
        ctx_gpu = self.btn_fan_gpu.get_style_context()

        for cls in ["active"]:
            if is_cpu:
                ctx_cpu.add_class(cls)
                ctx_gpu.remove_class(cls)
            else:
                ctx_gpu.add_class(cls)
                ctx_cpu.remove_class(cls)

        # Update mode button
        data = self.app.monitor.get_cached()
        if data:
            self._update_fan_ui(data)

    def _toggle_fan_mode(self, btn):
        data = self.app.monitor.get_cached()
        if not data or not data["can_write"]:
            return

        target = self.app.fan_target
        key = f"{target}_fan_mode"
        current = data.get(key, "auto")
        new_mode = "auto" if current == "custom" else "custom"
        self.app.set_fan_mode(target, new_mode)

    def _on_pwm_slider(self, scale):
        self.fan_pwm_value.set_text(str(int(scale.get_value())))
        # Only start holdoff for user-initiated changes (not programmatic)
        if not self._slider_programmatic:
            self._begin_slider_holdoff()

    def _on_slider_interact(self, widget, event):
        self._begin_slider_holdoff()
        return False  # propagate

    def _on_slider_interact_end(self, widget, event):
        # Extend holdoff briefly after release so final value settles
        self._begin_slider_holdoff(800)
        return False

    def _begin_slider_holdoff(self, extra_ms=500):
        self._slider_holdoff = True
        # Cancel any pending reset and schedule a new one
        if self._slider_holdoff_timer:
            GLib.source_remove(self._slider_holdoff_timer)
        self._slider_holdoff_timer = GLib.timeout_add(extra_ms, self._reset_slider_holdoff)

    def _reset_slider_holdoff(self):
        self._slider_holdoff = False
        self._slider_holdoff_timer = 0
        return GLib.SOURCE_REMOVE

    def _apply_fan_pwm(self, btn):
        pwm = int(self.fan_pwm_slider.get_value())
        self.app.set_fan_pwm(self.app.fan_target, pwm)

    def _open_web_ui(self, btn):
        url = "http://localhost:8080"
        # Start the web server if not already running
        try:
            import urllib.request
            urllib.request.urlopen("http://localhost:8080/api/status", timeout=1)
        except Exception:
            # Server not running — start it
            server_script = Path(__file__).parent / "rogpower-server.py"
            if server_script.exists():
                subprocess.Popen(
                    [sys.executable, str(server_script), "--port", "8080"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                )
                # Wait for server to come up
                import urllib.request
                for _ in range(10):
                    time.sleep(0.5)
                    try:
                        urllib.request.urlopen("http://localhost:8080/api/status", timeout=1)
                        break
                    except Exception:
                        continue

        # When running as root (sudo), we need to open the browser as the
        # original user so it connects to the user's desktop session.
        sudo_user = os.environ.get("SUDO_USER", "")
        display = os.environ.get("DISPLAY", ":0")
        if sudo_user:
            try:
                subprocess.Popen(
                    ["sudo", "-u", sudo_user, "xdg-open", url],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    env={**os.environ, "DISPLAY": display}
                )
                return
            except Exception:
                pass
        # Fallback: try as current user
        try:
            subprocess.Popen(
                ["xdg-open", url],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env={**os.environ, "DISPLAY": display}
            )
        except Exception:
            for browser in ["firefox", "google-chrome", "chromium-browser", "chromium"]:
                try:
                    subprocess.Popen([browser, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    break
                except FileNotFoundError:
                    continue

    def _on_focus_out(self, widget, event):
        self.hide()
        return True

    # ── Update UI ──
    def update(self, d):
        if not d:
            return

        # Subtitle
        status = "Root · Live" if d["can_write"] else "Live (read-only)"
        self.subtitle.set_text(status)

        # Dot
        color = "#2ed573" if d["hwmon_ok"] else "#ffa502"
        self.dot.set_markup(f'<span foreground="{color}">●</span>')

        # Stats
        for key, w in self.stat_widgets.items():
            val = d.get(key)
            if val is None:
                continue

            if isinstance(val, float):
                text = f"{val:.1f}"
            elif isinstance(val, bool):
                text = "ON" if val else "OFF"
            else:
                text = str(val)

            if w["unit"]:
                text += w["unit"]

            w["value"].set_text(text)
            w["sub"].set_text(w["unit"] if w["unit"] else "")

            # Color — Pango doesn't support CSS class=, map to foreground color
            color_class = w["color_fn"](d) if callable(w["color_fn"]) else ""
            color_map = {
                "color-green": "#2ed573",
                "color-yellow": "#ffa502",
                "color-orange": "#ff6348",
                "color-red": "#ff4757",
                "color-accent": "#e63946",
                "color-cyan": "#1e90ff",
            }
            fg = color_map.get(color_class, "")
            if fg:
                w["value"].set_markup(f'<span foreground="{fg}">{text}</span>')
            else:
                w["value"].set_text(text)

        # RAM
        self.ram_label.set_text(f'{d["ram_used_gb"]:.1f} / {d["ram_total_gb"]:.1f} GB ({d["ram_pct"]:.0f}%)')
        self.ram_bar.set_fraction(d["ram_pct"] / 100.0)

        # Fan UI
        self._update_fan_ui(d)

        # Profile buttons
        current_prof = d.get("platform_profile", "balanced")
        for key, btn in self.profile_buttons.items():
            ctx = btn.get_style_context()
            if key == current_prof:
                ctx.add_class("active")
            else:
                ctx.remove_class("active")

        # Clock
        now = time.localtime()
        self.clock_lbl.set_text(f"{now.tm_hour:02d}:{now.tm_min:02d}:{now.tm_sec:02d}")

    def _update_fan_ui(self, d):
        target = self.app.fan_target
        is_cpu = target == "cpu"
        rpm = d["cpu_fan_rpm"] if is_cpu else d["gpu_fan_rpm"]
        mode = d["cpu_fan_mode"] if is_cpu else d["gpu_fan_mode"]
        temp = d["cpu_temp_c"] if is_cpu else d["gpu_temp_c"]

        self.fan_info_label.set_text(
            f"{'CPU' if is_cpu else 'GPU'} Fan: {rpm} RPM | Temp: {temp:.0f}°C | {mode.title()}"
        )

        self.btn_fan_mode.set_label(mode.title())

        # Only update slider from backend data when the user is NOT interacting.
        # During any interaction (drag, scroll, click), the slider must reflect
        # the user's intent, not the hardware's current state.
        if not self._slider_holdoff:
            curve = d["cpu_fan_curve"] if is_cpu else d["gpu_fan_curve"]
            if curve and len(curve) > 3:
                mid_pwm = curve[3].get("pwm", 128)
                # Mark set_value as programmatic so it doesn't trigger holdoff
                self._slider_programmatic = True
                self.fan_pwm_slider.set_value(mid_pwm)
                self._slider_programmatic = False
                self.fan_pwm_value.set_text(str(mid_pwm))


# ─── Tray Application ────────────────────────────────────────────────────────────

class RogTrayApp:
    def __init__(self):
        self.monitor = SensorMonitor()
        self.fan_target = "cpu"
        self.running = True
        self.popup = None

        # Take initial samples
        self.monitor.sample()
        time.sleep(0.25)
        self.monitor.sample()

        # Find a working icon name
        icon_name = self._find_icon()

        # Create indicator
        self.indicator = AyatanaAppIndicator3.Indicator.new(
            "rogpower-tray",
            icon_name,
            AyatanaAppIndicator3.IndicatorCategory.HARDWARE,
        )
        self.indicator.set_status(AyatanaAppIndicator3.IndicatorStatus.ACTIVE)
        self.indicator.set_title("ROG Flow X Power Control")

        # Middle-click → toggle popup panel
        self.menu_toggle_item = Gtk.MenuItem(label="Show/Hide Panel  (middle-click)")
        self.menu_toggle_item.connect("activate", self._toggle_popup)
        self.indicator.set_secondary_activate_target(self.menu_toggle_item)

        # Build menu (shown on left/right click on tray icon)
        self.menu = self._build_menu()
        self.indicator.set_menu(self.menu)

        # Scroll on tray icon → nothing special
        self.indicator.connect("scroll-event", self._on_scroll)

        # Start sensor thread
        self.sensor_thread = threading.Thread(target=self._sensor_loop, daemon=True)
        self.sensor_thread.start()

        # UI update timer (every 1s)
        GLib.timeout_add(1000, self._update_ui)

        # Create popup window (hidden initially)
        self.popup = RogPopup(self)

        print()
        print("═" * 52)
        print("  ROG Flow X Power Control — System Tray")
        print(f"  Root access: {'YES' if self.monitor.can_write else 'NO (read-only)'}")
        print(f"  Hardware:    {'All OK' if all(self.monitor.hwmon.values()) else 'Partial'}")
        print("═" * 52)
        print()
        print("Dependencies: python3-gi gir1.2-gtk-3.0")
        print("  gir1.2-ayatanaappindicator3-0.1  dbus-x11")
        print()
        print("GNOME users: If the icon doesn't appear, install:")
        print("  sudo apt install gnome-shell-extension-appindicator")
        print("  Then log out and back in (or Alt+F2 → r)")
        print()

    def _find_icon(self):
        """Find a working icon from the theme or fall back to a generic one."""
        icon_theme = Gtk.IconTheme.get_default()
        for name in ICON_NAMES:
            if icon_theme.has_icon(name):
                return name
        return "computer-symbolic"

    def _build_menu(self):
        menu = Gtk.Menu()

        # Show/Hide popup (also triggered by middle-click)
        menu.append(self.menu_toggle_item)

        menu.append(Gtk.SeparatorMenuItem())

        # Profiles submenu
        item_profiles = Gtk.MenuItem(label="Power Profile")
        profiles_menu = Gtk.Menu()

        for key, label in [("silent", "Silent"), ("balanced", "Balanced"),
                           ("performance", "Performance"), ("turbo", "Turbo")]:
            item = Gtk.MenuItem(label=label)
            item.connect("activate", lambda w, k=key: self.set_profile(k))
            profiles_menu.append(item)

        item_profiles.set_submenu(profiles_menu)
        menu.append(item_profiles)

        # Fan mode
        menu.append(Gtk.SeparatorMenuItem())

        item_fan_cpu_auto = Gtk.MenuItem(label="CPU Fan: Auto")
        item_fan_cpu_auto.connect("activate", lambda w: self.set_fan_mode("cpu", "auto"))
        menu.append(item_fan_cpu_auto)

        item_fan_cpu_custom = Gtk.MenuItem(label="CPU Fan: Custom Curve")
        item_fan_cpu_custom.connect("activate", lambda w: self.set_fan_mode("cpu", "custom"))
        menu.append(item_fan_cpu_custom)

        item_fan_gpu_auto = Gtk.MenuItem(label="GPU Fan: Auto")
        item_fan_gpu_auto.connect("activate", lambda w: self.set_fan_mode("gpu", "auto"))
        menu.append(item_fan_gpu_auto)

        item_fan_gpu_custom = Gtk.MenuItem(label="GPU Fan: Custom Curve")
        item_fan_gpu_custom.connect("activate", lambda w: self.set_fan_mode("gpu", "custom"))
        menu.append(item_fan_gpu_custom)

        menu.append(Gtk.SeparatorMenuItem())

        # Open Web UI
        item_web = Gtk.MenuItem(label="Open Web UI")
        item_web.connect("activate", lambda w: self._open_web_ui(None))
        menu.append(item_web)

        menu.append(Gtk.SeparatorMenuItem())

        # Quit
        item_quit = Gtk.MenuItem(label="Quit")
        item_quit.connect("activate", lambda w: Gtk.main_quit())
        menu.append(item_quit)

        menu.show_all()
        return menu

    # ── Actions ──
    def _toggle_popup(self, widget=None):
        if not self.popup:
            return
        if self.popup.get_visible():
            self.popup.hide()
        else:
            self._position_popup()
            self.popup.show_all()
            self.popup.present()

    def _position_popup(self):
        """Position the popup near the top-right corner (tray area).

        Gdk.Monitor.get_geometry() returns logical pixels that already
        account for the scale factor, so we must NOT divide by scale.
        We also add the monitor's origin (geom.x, geom.y) for
        multi-monitor setups.
        """
        display = Gdk.Display.get_default()
        if not display:
            return

        # Use the pointer's monitor to find where the tray icon likely is
        seat = display.get_default_seat()
        pointer = seat.get_pointer() if seat else None
        monitor = None
        if pointer:
            pointer_surface = pointer.get_position()[0] if hasattr(pointer, 'get_position') else None
            # Fallback: just use primary monitor
        if not monitor:
            monitor = display.get_primary_monitor()
        if not monitor:
            monitor = display.get_monitor(0)
        if not monitor:
            return

        geom = monitor.get_geometry()

        popup_w = 330
        popup_h = 560

        # Position at top-right of the monitor, just below any top panel.
        # geom.x/y is the monitor's origin in the global coordinate space.
        x = geom.x + geom.width - popup_w - 10
        y = geom.y + 28  # below the top bar / panel

        self.popup.move(x, y)

    def _on_scroll(self, indicator, steps, direction):
        self._toggle_popup()

    def set_profile(self, name):
        can_write = self.monitor.can_write
        data = self.monitor.get_cached()
        if data:
            can_write = data.get("can_write", False)

        if not can_write:
            print(f"  [WARN] Cannot set profile '{name}' — not running as root")
            return

        # Use the rogpower binary for comprehensive profile application.
        # It handles the correct ordering: platform profile → thermal policy →
        # fan curves (sets FANM=4) → PPT limits (requires FANM=4).
        if BIN_PATH.exists():
            r = subprocess.run(
                [str(BIN_PATH), "profile", "apply", name],
                capture_output=True, text=True, timeout=10
            )
            if r.returncode == 0:
                print(f"  Profile '{name}' applied via rogpower")
            else:
                print(f"  rogpower error: {r.stderr.strip()}")
        else:
            # Fallback: write platform profile directly
            if os.path.exists(PLATFORM_PROFILE):
                write_sysfs(PLATFORM_PROFILE, name)
                print(f"  Profile set to: {name} (limited — rogpower binary not found)")

    def set_fan_mode(self, target, mode):
        if not self.monitor.can_write:
            print(f"  [WARN] Cannot set fan mode — not running as root")
            return

        fan_id = 1 if target == "cpu" else 2
        val = 1 if mode == "custom" else 2
        ok = write_sysfs(f"{self.monitor.hwmon['asus_fan_curve']}/pwm{fan_id}_enable", val)
        if ok:
            print(f"  Fan {target}: set to {mode}")

    def set_fan_pwm(self, target, pwm):
        if not self.monitor.can_write:
            print(f"  [WARN] Cannot set fan PWM — not running as root")
            return

        fan_id = 1 if target == "cpu" else 2
        # Direct pwm{fan_id} writes are ignored by the EC when the fan is in
        # custom-curve or auto mode. Instead, write a flat fan curve (all 8
        # points at the target PWM) and enable custom mode. This is how
        # G-Helper handles manual fan control.
        temps = [30, 40, 50, 60, 70, 80, 90, 100]
        prefix = f"{self.monitor.hwmon['asus_fan_curve']}/pwm{fan_id}_auto_point"
        ok = True
        # Write all PWM points first, then all temp points
        for i in range(8):
            ok &= write_sysfs(f"{prefix}{i+1}_pwm", pwm)
        for i in range(8):
            ok &= write_sysfs(f"{prefix}{i+1}_temp", temps[i])
        # Enable custom mode (must be last)
        ok &= write_sysfs(f"{self.monitor.hwmon['asus_fan_curve']}/pwm{fan_id}_enable", 1)
        if ok:
            print(f"  Fan {target}: flat curve set to PWM {pwm} ({pwm*100//255}%)")

    # ── Sensor Thread ──
    def _sensor_loop(self):
        while self.running:
            self.monitor.sample()
            time.sleep(1.0)

    # ── UI Update ──
    def _update_ui(self):
        d = self.monitor.get_cached()
        if d and self.popup and self.popup.get_visible():
            self.popup.update(d)
        return True  # Keep the timer running


# ─── Main ────────────────────────────────────────────────────────────────────────

def main():
    # Handle SIGINT/SIGTERM gracefully
    signal.signal(signal.SIGINT, lambda s, f: Gtk.main_quit())
    signal.signal(signal.SIGTERM, lambda s, f: Gtk.main_quit())

    app = RogTrayApp()
    Gtk.main()


if __name__ == "__main__":
    main()

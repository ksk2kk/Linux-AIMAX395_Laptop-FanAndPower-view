#pragma once
#include <string>
#include <optional>
#include <filesystem>
#include <cstdint>

namespace sysfs {

std::optional<std::string> find_hwmon(const std::string& driver_name);

std::optional<int64_t> read_int(const std::filesystem::path& path);
std::optional<std::string> read_string(const std::filesystem::path& path);
bool write_int(const std::filesystem::path& path, int64_t value);
bool write_string(const std::filesystem::path& path, const std::string& value);
bool path_exists(const std::filesystem::path& path);

struct HwmonPaths {
    std::string k10temp;
    std::string amdgpu;
    std::string asus_fan;
    std::string asus_fan_curve;
    bool valid = false;
};

HwmonPaths discover_hwmon();

// Fixed paths
inline const std::string RAPL_ENERGY = "/sys/class/powercap/intel-rapl:0/energy_uj";
inline const std::string RAPL_MAX_RANGE = "/sys/class/powercap/intel-rapl:0/max_energy_range_uj";
inline const std::string PLATFORM_PROFILE = "/sys/firmware/acpi/platform_profile";
inline const std::string PLATFORM_PROFILE_CHOICES = "/sys/firmware/acpi/platform_profile_choices";
inline const std::string THERMAL_POLICY = "/sys/devices/platform/asus-nb-wmi/throttle_thermal_policy";
inline const std::string CPU_BOOST = "/sys/devices/system/cpu/cpufreq/boost";
inline const std::string BAT_STATUS = "/sys/class/power_supply/BAT0/status";
inline const std::string BAT_POWER = "/sys/class/power_supply/BAT0/power_now";
inline const std::string BAT_CAPACITY = "/sys/class/power_supply/BAT0/capacity";
inline const std::string BAT_ENERGY_NOW = "/sys/class/power_supply/BAT0/energy_now";
inline const std::string BAT_ENERGY_FULL = "/sys/class/power_supply/BAT0/energy_full";
inline const std::string BAT_CHARGE_LIMIT = "/sys/class/power_supply/BAT0/charge_control_end_threshold";
// PPT paths via asus-armoury firmware-attributes (newer kernel interface)
inline const std::string PPT_PL1 = "/sys/devices/virtual/firmware-attributes/asus-armoury/attributes/ppt_pl1_spl/current_value";
inline const std::string PPT_PL2 = "/sys/devices/virtual/firmware-attributes/asus-armoury/attributes/ppt_pl2_sppt/current_value";
inline const std::string PPT_PL3 = "/sys/devices/virtual/firmware-attributes/asus-armoury/attributes/ppt_pl3_fppt/current_value";

// PPT paths via asus-nb-wmi (legacy WMI interface, more reliable on some hardware)
// Reference: ghelper writes to both backends because it's unpredictable which one
// actually propagates to the EC on any given ASUS model (Strix Halo / Flow X).
inline const std::string PPT_PL1_WMI = "/sys/devices/platform/asus-nb-wmi/ppt_pl1_spl";
inline const std::string PPT_PL2_WMI = "/sys/devices/platform/asus-nb-wmi/ppt_pl2_sppt";
inline const std::string PPT_PL3_WMI = "/sys/devices/platform/asus-nb-wmi/ppt_fppt";
inline const std::string PPT_APU_SPPT_WMI = "/sys/devices/platform/asus-nb-wmi/ppt_apu_sppt";
inline const std::string PPT_PLATFORM_SPPT_WMI = "/sys/devices/platform/asus-nb-wmi/ppt_platform_sppt";

inline const std::string CHARGE_MODE = "/sys/devices/virtual/firmware-attributes/asus-armoury/attributes/charge_mode/current_value";

std::string cpu_path(int cpu_id, const std::string& attr);

} // namespace sysfs

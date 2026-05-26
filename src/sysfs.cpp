#include "sysfs.hpp"
#include <fstream>
#include <sstream>
#include <algorithm>

namespace sysfs {

std::optional<int64_t> read_int(const std::filesystem::path& path) {
    std::ifstream f(path);
    if (!f.is_open()) return std::nullopt;
    int64_t val;
    if (!(f >> val)) return std::nullopt;
    return val;
}

std::optional<std::string> read_string(const std::filesystem::path& path) {
    std::ifstream f(path);
    if (!f.is_open()) return std::nullopt;
    std::string line;
    if (!std::getline(f, line)) return std::nullopt;
    while (!line.empty() && (line.back() == '\n' || line.back() == '\r' || line.back() == ' '))
        line.pop_back();
    return line;
}

bool write_int(const std::filesystem::path& path, int64_t value) {
    std::ofstream f(path);
    if (!f.is_open()) return false;
    f << value;
    f.flush();
    return f.good();
}

bool write_string(const std::filesystem::path& path, const std::string& value) {
    std::ofstream f(path);
    if (!f.is_open()) return false;
    f << value;
    f.flush();
    return f.good();
}

bool path_exists(const std::filesystem::path& path) {
    return std::filesystem::exists(path);
}

std::optional<std::string> find_hwmon(const std::string& driver_name) {
    const std::string base = "/sys/class/hwmon";
    if (!std::filesystem::exists(base)) return std::nullopt;

    for (auto& entry : std::filesystem::directory_iterator(base)) {
        auto name_path = entry.path() / "name";
        auto name = read_string(name_path);
        if (name && *name == driver_name) {
            return entry.path().string();
        }
    }
    return std::nullopt;
}

HwmonPaths discover_hwmon() {
    HwmonPaths paths;
    auto k10 = find_hwmon("k10temp");
    auto gpu = find_hwmon("amdgpu");
    auto asus = find_hwmon("asus");
    auto curve = find_hwmon("asus_custom_fan_curve");

    if (k10) paths.k10temp = *k10;
    if (gpu) paths.amdgpu = *gpu;
    if (asus) paths.asus_fan = *asus;
    if (curve) paths.asus_fan_curve = *curve;

    paths.valid = k10.has_value() && gpu.has_value() && asus.has_value() && curve.has_value();
    return paths;
}

std::string cpu_path(int cpu_id, const std::string& attr) {
    return "/sys/devices/system/cpu/cpu" + std::to_string(cpu_id) + "/cpufreq/" + attr;
}

} // namespace sysfs

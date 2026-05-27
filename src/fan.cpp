#include "fan.hpp"
#include "sysfs.hpp"
#include <iostream>
#include <sstream>

namespace fan {

static std::string s_hwmon_fan;
static std::string s_hwmon_curve;

void init(const std::string& hwmon_fan, const std::string& hwmon_curve) {
    s_hwmon_fan = hwmon_fan;
    s_hwmon_curve = hwmon_curve;
}

int get_cpu_rpm() {
    auto v = sysfs::read_int(s_hwmon_fan + "/fan1_input");
    return static_cast<int>(v.value_or(0));
}

int get_gpu_rpm() {
    auto v = sysfs::read_int(s_hwmon_fan + "/fan2_input");
    return static_cast<int>(v.value_or(0));
}

FanCurve get_curve(int fan_id) {
    FanCurve curve{};
    std::string prefix = s_hwmon_curve + "/pwm" + std::to_string(fan_id) + "_auto_point";
    for (int i = 0; i < 8; i++) {
        std::string idx = std::to_string(i + 1);
        auto t = sysfs::read_int(prefix + idx + "_temp");
        auto p = sysfs::read_int(prefix + idx + "_pwm");
        curve[i].temp = static_cast<int>(t.value_or(0));
        curve[i].pwm = static_cast<int>(p.value_or(0));
    }
    return curve;
}

bool set_curve(int fan_id, const FanCurve& curve) {
    std::string prefix = s_hwmon_curve + "/pwm" + std::to_string(fan_id) + "_auto_point";
    // Write all PWM points first, then all temp points, then enable.
    // This ordering matches asusctl and prevents the EC from seeing
    // an inconsistent intermediate state (partial temp + old PWM).
    for (int i = 0; i < 8; i++) {
        std::string idx = std::to_string(i + 1);
        if (!sysfs::write_int(prefix + idx + "_pwm", curve[i].pwm)) return false;
    }
    for (int i = 0; i < 8; i++) {
        std::string idx = std::to_string(i + 1);
        if (!sysfs::write_int(prefix + idx + "_temp", curve[i].temp)) return false;
    }
    // Enable custom mode MUST be last — it tells the EC to apply the curve.
    if (!set_mode(fan_id, "custom")) return false;
    return true;
}

std::string get_mode(int fan_id) {
    auto v = sysfs::read_int(s_hwmon_curve + "/pwm" + std::to_string(fan_id) + "_enable");
    if (!v) return "unknown";
    return (*v == 1) ? "custom" : "auto";
}

bool set_mode(int fan_id, const std::string& mode) {
    int val = (mode == "custom") ? 1 : 2;
    return sysfs::write_int(s_hwmon_curve + "/pwm" + std::to_string(fan_id) + "_enable", val);
}

FanCurve parse_curve(const std::string& input) {
    FanCurve curve{};
    std::istringstream ss(input);
    std::string pair;
    int idx = 0;
    while (std::getline(ss, pair, ',') && idx < 8) {
        auto colon = pair.find(':');
        if (colon == std::string::npos) continue;
        curve[idx].temp = std::stoi(pair.substr(0, colon));
        curve[idx].pwm = std::stoi(pair.substr(colon + 1));
        idx++;
    }
    if (idx != 8) {
        curve[0].temp = -1; // sentinel for parse error
    }
    return curve;
}

std::vector<std::string> validate_curve(const FanCurve& curve) {
    std::vector<std::string> errors;
    if (curve[0].temp == -1) {
        errors.push_back("Curve must have exactly 8 points (temp:pwm,temp:pwm,...)");
        return errors;
    }
    for (int i = 0; i < 8; i++) {
        if (curve[i].temp < 30 || curve[i].temp > 100)
            errors.push_back("Point " + std::to_string(i+1) + ": temp " + std::to_string(curve[i].temp) + " out of range [30-100]");
        if (curve[i].pwm < 0 || curve[i].pwm > 255)
            errors.push_back("Point " + std::to_string(i+1) + ": pwm " + std::to_string(curve[i].pwm) + " out of range [0-255]");
        if (i > 0 && curve[i].temp <= curve[i-1].temp)
            errors.push_back("Point " + std::to_string(i+1) + ": temp must be > previous (" + std::to_string(curve[i-1].temp) + ")");
        if (i > 0 && curve[i].pwm < curve[i-1].pwm)
            errors.push_back("Point " + std::to_string(i+1) + ": pwm must be >= previous (" + std::to_string(curve[i-1].pwm) + ")");
    }
    return errors;
}

void cmd_show() {
    std::cout << "Fan Status:" << std::endl;
    std::cout << "  CPU Fan:  " << get_cpu_rpm() << " RPM  [mode: " << get_mode(1) << "]" << std::endl;
    std::cout << "  GPU Fan:  " << get_gpu_rpm() << " RPM  [mode: " << get_mode(2) << "]" << std::endl;
    std::cout << std::endl;

    auto cpu_curve = get_curve(1);
    std::cout << "  CPU Fan Curve:" << std::endl;
    std::cout << "    Point  Temp(C)  PWM  (~%)" << std::endl;
    for (int i = 0; i < 8; i++) {
        int pct = cpu_curve[i].pwm * 100 / 255;
        std::cout << "      " << (i+1) << "     " << cpu_curve[i].temp << "      " << cpu_curve[i].pwm << "    " << pct << "%" << std::endl;
    }
    std::cout << std::endl;

    auto gpu_curve = get_curve(2);
    std::cout << "  GPU Fan Curve:" << std::endl;
    std::cout << "    Point  Temp(C)  PWM  (~%)" << std::endl;
    for (int i = 0; i < 8; i++) {
        int pct = gpu_curve[i].pwm * 100 / 255;
        std::cout << "      " << (i+1) << "     " << gpu_curve[i].temp << "      " << gpu_curve[i].pwm << "    " << pct << "%" << std::endl;
    }
}

void cmd_curve(const std::string& target, const std::string& curve_str) {
    int fan_id = (target == "cpu") ? 1 : 2;
    auto curve = parse_curve(curve_str);
    auto errors = validate_curve(curve);
    if (!errors.empty()) {
        std::cerr << "Invalid fan curve:" << std::endl;
        for (auto& e : errors) std::cerr << "  - " << e << std::endl;
        return;
    }
    if (!set_curve(fan_id, curve)) {
        std::cerr << "Failed to write fan curve (permission denied?)" << std::endl;
        return;
    }
    std::cout << "Fan curve set for " << target << " fan (custom mode enabled):" << std::endl;
    for (int i = 0; i < 8; i++) {
        std::cout << "  " << curve[i].temp << "C -> PWM " << curve[i].pwm << " (" << (curve[i].pwm * 100 / 255) << "%)" << std::endl;
    }
}

void cmd_mode(const std::string& mode, const std::string& target) {
    if (mode != "auto" && mode != "custom") {
        std::cerr << "Error: mode must be 'auto' or 'custom'" << std::endl;
        return;
    }
    if (target == "all" || target == "cpu") {
        if (set_mode(1, mode))
            std::cout << "CPU fan mode: " << mode << std::endl;
        else
            std::cerr << "Failed to set CPU fan mode" << std::endl;
    }
    if (target == "all" || target == "gpu") {
        if (set_mode(2, mode))
            std::cout << "GPU fan mode: " << mode << std::endl;
        else
            std::cerr << "Failed to set GPU fan mode" << std::endl;
    }
}

} // namespace fan

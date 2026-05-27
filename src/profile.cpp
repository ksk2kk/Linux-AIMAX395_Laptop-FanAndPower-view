#include "profile.hpp"
#include "sysfs.hpp"
#include "cpu.hpp"
#include "fan.hpp"
#include "ppt.hpp"
#include <iostream>
#include <fstream>
#include <sstream>
#include <filesystem>
#include <cstdlib>

namespace profile {

static Profile builtin_silent() {
    Profile p;
    p.name = "silent";
    p.platform_profile = "quiet";
    p.thermal_policy = 2;
    p.governor = "powersave";
    p.boost = false;
    p.pl1 = 28; p.pl2 = 32; p.pl3 = 45;
    p.fan_mode = "auto";
    p.cpu_fan_curve = {{{40,0},{50,5},{55,15},{60,25},{65,35},{70,50},{75,65},{80,80}}};
    p.gpu_fan_curve = {{{40,0},{50,5},{55,15},{60,25},{65,35},{70,50},{75,65},{80,80}}};
    return p;
}

static Profile builtin_balanced() {
    Profile p;
    p.name = "balanced";
    p.platform_profile = "balanced";
    p.thermal_policy = 0;
    p.governor = "powersave";
    p.boost = true;
    p.pl1 = 60; p.pl2 = 75; p.pl3 = 86;
    p.fan_mode = "auto";
    p.cpu_fan_curve = {{{48,2},{53,22},{57,30},{60,43},{63,56},{65,68},{70,89},{76,102}}};
    p.gpu_fan_curve = {{{48,2},{53,22},{57,33},{60,45},{63,58},{65,71},{70,94},{76,107}}};
    return p;
}

static Profile builtin_performance() {
    Profile p;
    p.name = "performance";
    p.platform_profile = "performance";
    p.thermal_policy = 1;
    p.governor = "performance";
    p.boost = true;
    p.pl1 = 80; p.pl2 = 92; p.pl3 = 93;
    p.fan_mode = "custom";
    p.cpu_fan_curve = {{{45,20},{50,40},{55,60},{60,90},{65,120},{70,160},{75,200},{80,255}}};
    p.gpu_fan_curve = {{{45,20},{50,40},{55,60},{60,90},{65,120},{70,160},{75,200},{80,255}}};
    return p;
}

static Profile builtin_turbo() {
    Profile p;
    p.name = "turbo";
    p.platform_profile = "performance";
    p.thermal_policy = 1;
    p.governor = "performance";
    p.boost = true;
    p.pl1 = 80; p.pl2 = 92; p.pl3 = 93;
    p.fan_mode = "custom";
    p.cpu_fan_curve = {{{40,60},{45,80},{50,110},{55,140},{60,170},{65,200},{70,230},{75,255}}};
    p.gpu_fan_curve = {{{40,60},{45,80},{50,110},{55,140},{60,170},{65,200},{70,230},{75,255}}};
    return p;
}

std::string get_profiles_dir() {
    const char* home = std::getenv("HOME");
    if (home) {
        std::string user_dir = std::string(home) + "/.config/rogpower/profiles";
        if (std::filesystem::exists(user_dir)) return user_dir;
    }
    // Check relative to executable
    if (std::filesystem::exists("profiles")) return "profiles";
    return "";
}

static bool parse_conf_profile(const std::string& path, Profile& p) {
    std::ifstream f(path);
    if (!f.is_open()) return false;

    std::string line;
    std::string section;
    while (std::getline(f, line)) {
        if (line.empty() || line[0] == '#') continue;
        if (line[0] == '[') {
            section = line.substr(1, line.find(']') - 1);
            continue;
        }
        auto eq = line.find('=');
        if (eq == std::string::npos) continue;
        std::string key = line.substr(0, eq);
        std::string val = line.substr(eq + 1);
        // trim
        while (!key.empty() && key.back() == ' ') key.pop_back();
        while (!val.empty() && val.front() == ' ') val.erase(val.begin());

        if (section == "platform") {
            if (key == "profile") p.platform_profile = val;
            else if (key == "thermal_policy") p.thermal_policy = std::stoi(val);
        } else if (section == "cpu") {
            if (key == "governor") p.governor = val;
            else if (key == "boost") p.boost = (val == "true" || val == "1");
        } else if (section == "ppt") {
            if (key == "pl1") p.pl1 = std::stoi(val);
            else if (key == "pl2") p.pl2 = std::stoi(val);
            else if (key == "pl3") p.pl3 = std::stoi(val);
        } else if (section == "fan") {
            if (key == "mode") p.fan_mode = val;
            else if (key == "cpu_curve") p.cpu_fan_curve = fan::parse_curve(val);
            else if (key == "gpu_curve") p.gpu_fan_curve = fan::parse_curve(val);
        }
    }
    return true;
}

Profile load_profile(const std::string& name) {
    // Check builtins first
    if (name == "silent") return builtin_silent();
    if (name == "balanced") return builtin_balanced();
    if (name == "performance") return builtin_performance();
    if (name == "turbo") return builtin_turbo();

    // Try user config
    Profile p;
    p.name = name;
    std::string dir = get_profiles_dir();
    if (!dir.empty()) {
        std::string path = dir + "/" + name + ".conf";
        if (parse_conf_profile(path, p)) return p;
    }

    // Fallback
    std::cerr << "Profile '" << name << "' not found, using balanced" << std::endl;
    return builtin_balanced();
}

bool apply_profile(const Profile& p) {
    bool ok = true;

    // 1. Platform profile (NOTE: this resets any active custom fan curves)
    if (!sysfs::write_string(sysfs::PLATFORM_PROFILE, p.platform_profile)) {
        std::cerr << "  Warning: failed to set platform profile" << std::endl;
        ok = false;
    }

    // 2. Thermal policy (NOTE: this may also affect fan curves)
    if (!sysfs::write_int(sysfs::THERMAL_POLICY, p.thermal_policy)) {
        std::cerr << "  Warning: failed to set thermal policy" << std::endl;
        ok = false;
    }

    // 3. CPU
    if (!cpu::set_governor(p.governor)) {
        std::cerr << "  Warning: failed to set governor" << std::endl;
        ok = false;
    }
    if (!cpu::set_boost(p.boost)) {
        std::cerr << "  Warning: failed to set boost" << std::endl;
        ok = false;
    }

    // 4. Fan curves FIRST — must be active before PPT writes on many ASUS models.
    //    Writing platform_profile/thermal_policy (steps 1-2) disables custom curves,
    //    so we must re-apply them here. Setting a custom curve also sets FANM=4,
    //    which is required for the ACPI SPLX method to accept PPT values.
    if (p.fan_mode == "custom") {
        if (!fan::set_curve(1, p.cpu_fan_curve))
            std::cerr << "  Warning: failed to set CPU fan curve" << std::endl;
        if (!fan::set_curve(2, p.gpu_fan_curve))
            std::cerr << "  Warning: failed to set GPU fan curve" << std::endl;
    } else {
        fan::set_mode(1, "auto");
        fan::set_mode(2, "auto");
    }

    // 5. PPT — must come AFTER fan curves so FANM=4 is set.
    //    On ~30 ASUS ROG models, the BIOS silently ignores PPT writes
    //    unless a custom fan curve is active.
    if (!ppt::set_all(p.pl1, p.pl2, p.pl3)) {
        std::cerr << "  Warning: failed to set PPT" << std::endl;
        ok = false;
    }

    return ok;
}

bool save_current(const std::string& name) {
    const char* home = std::getenv("HOME");
    if (!home) return false;

    std::string dir = std::string(home) + "/.config/rogpower/profiles";
    std::filesystem::create_directories(dir);
    std::string path = dir + "/" + name + ".conf";

    auto prof_str = sysfs::read_string(sysfs::PLATFORM_PROFILE);
    auto tp = sysfs::read_int(sysfs::THERMAL_POLICY);
    auto limits = ppt::get_ppt();

    std::ofstream f(path);
    if (!f.is_open()) return false;

    f << "[platform]" << std::endl;
    f << "profile=" << prof_str.value_or("balanced") << std::endl;
    f << "thermal_policy=" << tp.value_or(0) << std::endl;
    f << std::endl;
    f << "[cpu]" << std::endl;
    f << "governor=" << cpu::get_governor() << std::endl;
    f << "boost=" << (cpu::get_boost() ? "true" : "false") << std::endl;
    f << std::endl;
    f << "[ppt]" << std::endl;
    f << "pl1=" << limits.pl1 << std::endl;
    f << "pl2=" << limits.pl2 << std::endl;
    f << "pl3=" << limits.pl3 << std::endl;
    f << std::endl;
    f << "[fan]" << std::endl;
    f << "mode=" << fan::get_mode(1) << std::endl;

    auto cpu_c = fan::get_curve(1);
    f << "cpu_curve=";
    for (int i = 0; i < 8; i++) {
        if (i > 0) f << ",";
        f << cpu_c[i].temp << ":" << cpu_c[i].pwm;
    }
    f << std::endl;

    auto gpu_c = fan::get_curve(2);
    f << "gpu_curve=";
    for (int i = 0; i < 8; i++) {
        if (i > 0) f << ",";
        f << gpu_c[i].temp << ":" << gpu_c[i].pwm;
    }
    f << std::endl;

    std::cout << "Profile saved to: " << path << std::endl;
    return true;
}

std::vector<std::string> list_profiles() {
    std::vector<std::string> names = {"silent", "balanced", "performance", "turbo"};

    std::string dir = get_profiles_dir();
    if (!dir.empty()) {
        for (auto& entry : std::filesystem::directory_iterator(dir)) {
            if (entry.path().extension() == ".conf") {
                std::string n = entry.path().stem().string();
                bool is_builtin = (n == "silent" || n == "balanced" || n == "performance" || n == "turbo");
                if (!is_builtin) names.push_back(n + " (custom)");
            }
        }
    }
    return names;
}

void cmd_list() {
    std::cout << "Available profiles:" << std::endl;
    auto names = list_profiles();
    for (auto& n : names) {
        std::cout << "  - " << n << std::endl;
    }
}

void cmd_apply(const std::string& name) {
    auto p = load_profile(name);
    std::cout << "Applying profile: " << p.name << std::endl;
    std::cout << "  Platform: " << p.platform_profile << ", Thermal: " << p.thermal_policy << std::endl;
    std::cout << "  CPU: " << p.governor << ", Boost: " << (p.boost ? "on" : "off") << std::endl;
    std::cout << "  PPT: " << p.pl1 << "/" << p.pl2 << "/" << p.pl3 << " W" << std::endl;
    std::cout << "  Fan: " << p.fan_mode << std::endl;

    if (apply_profile(p)) {
        std::cout << "Profile applied successfully." << std::endl;
    } else {
        std::cout << "Profile applied with warnings (see above)." << std::endl;
    }
}

void cmd_save(const std::string& name) {
    if (!save_current(name)) {
        std::cerr << "Failed to save profile" << std::endl;
    }
}

} // namespace profile

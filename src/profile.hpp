#pragma once
#include "ppt.hpp"
#include "fan.hpp"
#include <string>
#include <vector>

struct Profile {
    std::string name;
    std::string platform_profile; // quiet/balanced/performance
    int thermal_policy;           // 0=balanced, 1=turbo, 2=silent
    std::string governor;
    bool boost;
    int pl1, pl2, pl3;
    FanCurve cpu_fan_curve;
    FanCurve gpu_fan_curve;
    std::string fan_mode; // auto/custom
};

namespace profile {

std::vector<std::string> list_profiles();
Profile load_profile(const std::string& name);
bool apply_profile(const Profile& p);
bool save_current(const std::string& name);

void cmd_list();
void cmd_apply(const std::string& name);
void cmd_save(const std::string& name);

std::string get_profiles_dir();

} // namespace profile

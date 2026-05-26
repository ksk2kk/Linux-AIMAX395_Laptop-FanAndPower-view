#pragma once
#include "sysfs.hpp"
#include <chrono>
#include <string>

struct MonitorData {
    double package_power_w = 0.0;
    double gpu_power_w = 0.0;
    double battery_power_w = 0.0;
    double cpu_temp_c = 0.0;
    double gpu_temp_c = 0.0;
    int cpu_fan_rpm = 0;
    int gpu_fan_rpm = 0;
    int cpu_freq_mhz = 0;
    std::string governor;
    bool boost_enabled = false;
    std::string bat_status;
    int bat_capacity = 0;
    std::string platform_profile;
    int ppt_pl1 = 0;
    int ppt_pl2 = 0;
    int ppt_pl3 = 0;
};

class Monitor {
public:
    Monitor(const sysfs::HwmonPaths& paths);

    MonitorData sample();
    void print_once();
    void print_json();

private:
    sysfs::HwmonPaths hwmon_;
    int64_t prev_energy_uj_ = 0;
    std::chrono::steady_clock::time_point prev_time_;
    int64_t max_energy_range_ = 0;
    bool first_sample_ = true;

    double calc_rapl_power();
};

#include "monitor.hpp"
#include <iostream>
#include <iomanip>
#include <thread>
#include <numeric>

Monitor::Monitor(const sysfs::HwmonPaths& paths) : hwmon_(paths) {
    auto mr = sysfs::read_int(sysfs::RAPL_MAX_RANGE);
    max_energy_range_ = mr.value_or(0);
    prev_time_ = std::chrono::steady_clock::now();
    auto e = sysfs::read_int(sysfs::RAPL_ENERGY);
    prev_energy_uj_ = e.value_or(0);
}

double Monitor::calc_rapl_power() {
    auto energy = sysfs::read_int(sysfs::RAPL_ENERGY);
    auto now = std::chrono::steady_clock::now();

    if (!energy) return 0.0;

    if (first_sample_) {
        first_sample_ = false;
        prev_energy_uj_ = *energy;
        prev_time_ = now;
        return 0.0;
    }

    int64_t delta_energy = *energy - prev_energy_uj_;
    if (delta_energy < 0 && max_energy_range_ > 0) {
        delta_energy += max_energy_range_;
    }

    auto delta_time_us = std::chrono::duration_cast<std::chrono::microseconds>(now - prev_time_).count();
    if (delta_time_us <= 0) return 0.0;

    prev_energy_uj_ = *energy;
    prev_time_ = now;

    return static_cast<double>(delta_energy) / static_cast<double>(delta_time_us);
}

MonitorData Monitor::sample() {
    MonitorData d;

    d.package_power_w = calc_rapl_power();

    auto gpu_pw = sysfs::read_int(hwmon_.amdgpu + "/power1_average");
    d.gpu_power_w = gpu_pw ? static_cast<double>(*gpu_pw) / 1000000.0 : 0.0;

    auto bat_pw = sysfs::read_int(sysfs::BAT_POWER);
    d.battery_power_w = bat_pw ? static_cast<double>(*bat_pw) / 1000000.0 : 0.0;

    auto cpu_t = sysfs::read_int(hwmon_.k10temp + "/temp1_input");
    d.cpu_temp_c = cpu_t ? static_cast<double>(*cpu_t) / 1000.0 : 0.0;

    auto gpu_t = sysfs::read_int(hwmon_.amdgpu + "/temp1_input");
    d.gpu_temp_c = gpu_t ? static_cast<double>(*gpu_t) / 1000.0 : 0.0;

    auto f1 = sysfs::read_int(hwmon_.asus_fan + "/fan1_input");
    d.cpu_fan_rpm = f1.value_or(0);
    auto f2 = sysfs::read_int(hwmon_.asus_fan + "/fan2_input");
    d.gpu_fan_rpm = f2.value_or(0);

    int64_t total_freq = 0;
    int count = 0;
    for (int i = 0; i < 32; i++) {
        auto freq = sysfs::read_int(sysfs::cpu_path(i, "scaling_cur_freq"));
        if (freq) {
            total_freq += *freq;
            count++;
        }
    }
    d.cpu_freq_mhz = count > 0 ? static_cast<int>(total_freq / count / 1000) : 0;

    auto gov = sysfs::read_string(sysfs::cpu_path(0, "scaling_governor"));
    d.governor = gov.value_or("unknown");

    auto boost = sysfs::read_int(sysfs::CPU_BOOST);
    d.boost_enabled = boost.value_or(0) == 1;

    auto bat_st = sysfs::read_string(sysfs::BAT_STATUS);
    d.bat_status = bat_st.value_or("Unknown");

    auto bat_cap = sysfs::read_int(sysfs::BAT_CAPACITY);
    d.bat_capacity = static_cast<int>(bat_cap.value_or(0));

    auto prof = sysfs::read_string(sysfs::PLATFORM_PROFILE);
    d.platform_profile = prof.value_or("unknown");

    auto pl1 = sysfs::read_int(sysfs::PPT_PL1);
    d.ppt_pl1 = static_cast<int>(pl1.value_or(0));
    auto pl2 = sysfs::read_int(sysfs::PPT_PL2);
    d.ppt_pl2 = static_cast<int>(pl2.value_or(0));
    auto pl3 = sysfs::read_int(sysfs::PPT_PL3);
    d.ppt_pl3 = static_cast<int>(pl3.value_or(0));

    return d;
}

void Monitor::print_once() {
    // Take initial RAPL reading, wait briefly, then sample
    std::this_thread::sleep_for(std::chrono::milliseconds(500));
    auto d = sample();

    std::cout << "=== ROG Flow X Power Monitor ===" << std::endl;
    std::cout << std::fixed << std::setprecision(1);
    std::cout << std::endl;
    std::cout << "  POWER" << std::endl;
    std::cout << "    Package (RAPL):   " << d.package_power_w << " W" << std::endl;
    std::cout << "    GPU (amdgpu):     " << d.gpu_power_w << " W" << std::endl;
    std::cout << "    Battery:          " << d.bat_status << " (" << d.battery_power_w << " W)" << std::endl;
    std::cout << std::endl;
    std::cout << "  TEMPERATURES" << std::endl;
    std::cout << "    CPU (Tctl):       " << d.cpu_temp_c << " °C" << std::endl;
    std::cout << "    GPU (edge):       " << d.gpu_temp_c << " °C" << std::endl;
    std::cout << std::endl;
    std::cout << "  FANS" << std::endl;
    std::cout << "    CPU Fan:          " << d.cpu_fan_rpm << " RPM" << std::endl;
    std::cout << "    GPU Fan:          " << d.gpu_fan_rpm << " RPM" << std::endl;
    std::cout << std::endl;
    std::cout << "  CPU" << std::endl;
    std::cout << "    Governor:         " << d.governor << std::endl;
    std::cout << "    Boost:            " << (d.boost_enabled ? "enabled" : "disabled") << std::endl;
    std::cout << "    Avg Frequency:    " << d.cpu_freq_mhz << " MHz" << std::endl;
    std::cout << std::endl;
    std::cout << "  PPT LIMITS" << std::endl;
    std::cout << "    PL1 (SPL):        " << d.ppt_pl1 << " W  [28-80]" << std::endl;
    std::cout << "    PL2 (SPPT):       " << d.ppt_pl2 << " W  [32-92]" << std::endl;
    std::cout << "    PL3 (fPPT):       " << d.ppt_pl3 << " W  [45-93]" << std::endl;
    std::cout << std::endl;
    std::cout << "  PROFILE: " << d.platform_profile << std::endl;
    std::cout << "  BATTERY: " << d.bat_capacity << "%" << std::endl;
}

void Monitor::print_json() {
    std::this_thread::sleep_for(std::chrono::milliseconds(500));
    auto d = sample();

    std::cout << "{" << std::endl;
    std::cout << "  \"package_power_w\": " << std::fixed << std::setprecision(2) << d.package_power_w << "," << std::endl;
    std::cout << "  \"gpu_power_w\": " << d.gpu_power_w << "," << std::endl;
    std::cout << "  \"battery_power_w\": " << d.battery_power_w << "," << std::endl;
    std::cout << "  \"cpu_temp_c\": " << d.cpu_temp_c << "," << std::endl;
    std::cout << "  \"gpu_temp_c\": " << d.gpu_temp_c << "," << std::endl;
    std::cout << "  \"cpu_fan_rpm\": " << d.cpu_fan_rpm << "," << std::endl;
    std::cout << "  \"gpu_fan_rpm\": " << d.gpu_fan_rpm << "," << std::endl;
    std::cout << "  \"cpu_freq_mhz\": " << d.cpu_freq_mhz << "," << std::endl;
    std::cout << "  \"governor\": \"" << d.governor << "\"," << std::endl;
    std::cout << "  \"boost\": " << (d.boost_enabled ? "true" : "false") << "," << std::endl;
    std::cout << "  \"battery_status\": \"" << d.bat_status << "\"," << std::endl;
    std::cout << "  \"battery_capacity\": " << d.bat_capacity << "," << std::endl;
    std::cout << "  \"platform_profile\": \"" << d.platform_profile << "\"," << std::endl;
    std::cout << "  \"ppt_pl1_w\": " << d.ppt_pl1 << "," << std::endl;
    std::cout << "  \"ppt_pl2_w\": " << d.ppt_pl2 << "," << std::endl;
    std::cout << "  \"ppt_pl3_w\": " << d.ppt_pl3 << std::endl;
    std::cout << "}" << std::endl;
}

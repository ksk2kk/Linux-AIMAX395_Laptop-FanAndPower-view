#include "cpu.hpp"
#include "sysfs.hpp"
#include <iostream>
#include <filesystem>

namespace cpu {

int get_num_cpus() {
    int count = 0;
    while (std::filesystem::exists(sysfs::cpu_path(count, "scaling_governor"))) {
        count++;
    }
    return count;
}

std::string get_governor() {
    auto g = sysfs::read_string(sysfs::cpu_path(0, "scaling_governor"));
    return g.value_or("unknown");
}

bool set_governor(const std::string& gov) {
    int ncpus = get_num_cpus();
    bool ok = true;
    for (int i = 0; i < ncpus; i++) {
        if (!sysfs::write_string(sysfs::cpu_path(i, "scaling_governor"), gov))
            ok = false;
    }
    return ok;
}

bool get_boost() {
    auto b = sysfs::read_int(sysfs::CPU_BOOST);
    return b.value_or(0) == 1;
}

bool set_boost(bool enabled) {
    return sysfs::write_int(sysfs::CPU_BOOST, enabled ? 1 : 0);
}

std::string get_epp() {
    auto e = sysfs::read_string(sysfs::cpu_path(0, "energy_performance_preference"));
    return e.value_or("unknown");
}

bool set_epp(const std::string& epp) {
    int ncpus = get_num_cpus();
    bool ok = true;
    for (int i = 0; i < ncpus; i++) {
        if (!sysfs::write_string(sysfs::cpu_path(i, "energy_performance_preference"), epp))
            ok = false;
    }
    return ok;
}

int get_avg_freq_mhz() {
    int ncpus = get_num_cpus();
    int64_t total = 0;
    int count = 0;
    for (int i = 0; i < ncpus; i++) {
        auto f = sysfs::read_int(sysfs::cpu_path(i, "scaling_cur_freq"));
        if (f) { total += *f; count++; }
    }
    return count > 0 ? static_cast<int>(total / count / 1000) : 0;
}

void cmd_show() {
    std::cout << "CPU Status:" << std::endl;
    std::cout << "  Cores:       " << get_num_cpus() << " threads" << std::endl;
    std::cout << "  Governor:    " << get_governor() << std::endl;
    std::cout << "  Boost:       " << (get_boost() ? "enabled" : "disabled") << std::endl;
    std::cout << "  EPP:         " << get_epp() << std::endl;
    std::cout << "  Avg Freq:    " << get_avg_freq_mhz() << " MHz" << std::endl;

    auto min_f = sysfs::read_int(sysfs::cpu_path(0, "cpuinfo_min_freq"));
    auto max_f = sysfs::read_int(sysfs::cpu_path(0, "cpuinfo_max_freq"));
    if (min_f && max_f) {
        std::cout << "  Freq Range:  " << (*min_f / 1000) << " - " << (*max_f / 1000) << " MHz" << std::endl;
    }
}

void cmd_governor(const std::string& gov) {
    if (gov != "powersave" && gov != "performance") {
        std::cerr << "Error: governor must be 'powersave' or 'performance'" << std::endl;
        return;
    }
    if (set_governor(gov)) {
        std::cout << "Governor set to: " << gov << std::endl;
    } else {
        std::cerr << "Failed to set governor (permission denied?)" << std::endl;
    }
}

void cmd_boost(const std::string& state) {
    if (state != "on" && state != "off") {
        std::cerr << "Error: boost must be 'on' or 'off'" << std::endl;
        return;
    }
    if (set_boost(state == "on")) {
        std::cout << "CPU boost: " << state << std::endl;
    } else {
        std::cerr << "Failed to set boost (permission denied?)" << std::endl;
    }
}

} // namespace cpu

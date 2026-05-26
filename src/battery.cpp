#include "battery.hpp"
#include "sysfs.hpp"
#include <iostream>

namespace battery {

void cmd_show() {
    auto status = sysfs::read_string(sysfs::BAT_STATUS);
    auto capacity = sysfs::read_int(sysfs::BAT_CAPACITY);
    auto power = sysfs::read_int(sysfs::BAT_POWER);
    auto energy_now = sysfs::read_int(sysfs::BAT_ENERGY_NOW);
    auto energy_full = sysfs::read_int(sysfs::BAT_ENERGY_FULL);
    auto charge_limit = sysfs::read_int(sysfs::BAT_CHARGE_LIMIT);
    auto charge_mode = sysfs::read_int(sysfs::CHARGE_MODE);

    std::cout << "Battery Status:" << std::endl;
    std::cout << "  Status:       " << status.value_or("Unknown") << std::endl;
    std::cout << "  Capacity:     " << capacity.value_or(0) << "%" << std::endl;

    double pw = power ? static_cast<double>(*power) / 1000000.0 : 0.0;
    std::cout << "  Power:        " << pw << " W" << std::endl;

    if (energy_now && energy_full) {
        double now_wh = static_cast<double>(*energy_now) / 1000000.0;
        double full_wh = static_cast<double>(*energy_full) / 1000000.0;
        std::cout << "  Energy:       " << now_wh << " / " << full_wh << " Wh" << std::endl;
    }

    std::cout << "  Charge Limit: " << charge_limit.value_or(100) << "%" << std::endl;

    int cm = static_cast<int>(charge_mode.value_or(0));
    std::string mode_str;
    switch (cm) {
        case 0: mode_str = "Full Capacity (100%)"; break;
        case 1: mode_str = "Balanced (80%)"; break;
        case 2: mode_str = "Maximum Lifespan (60%)"; break;
        default: mode_str = "Unknown (" + std::to_string(cm) + ")";
    }
    std::cout << "  Charge Mode:  " << mode_str << std::endl;
}

void cmd_limit(int percent) {
    if (percent < 60 || percent > 100) {
        std::cerr << "Error: charge limit must be 60-100%" << std::endl;
        return;
    }
    if (sysfs::write_int(sysfs::BAT_CHARGE_LIMIT, percent)) {
        std::cout << "Charge limit set to: " << percent << "%" << std::endl;
    } else {
        std::cerr << "Failed to set charge limit (permission denied?)" << std::endl;
    }
}

void cmd_mode(int mode) {
    if (mode < 0 || mode > 2) {
        std::cerr << "Error: charge mode must be 0 (full), 1 (balanced/80%), or 2 (lifespan/60%)" << std::endl;
        return;
    }
    if (sysfs::write_int(sysfs::CHARGE_MODE, mode)) {
        std::string desc;
        switch (mode) {
            case 0: desc = "Full Capacity"; break;
            case 1: desc = "Balanced (80%)"; break;
            case 2: desc = "Maximum Lifespan (60%)"; break;
        }
        std::cout << "Charge mode set to: " << desc << std::endl;
    } else {
        std::cerr << "Failed to set charge mode (permission denied?)" << std::endl;
    }
}

} // namespace battery

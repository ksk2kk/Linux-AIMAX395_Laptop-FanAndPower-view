#include "ppt.hpp"
#include "sysfs.hpp"
#include "fan.hpp"
#include <iostream>

namespace ppt {

PPTLimits get_ppt() {
    PPTLimits l;
    auto v1 = sysfs::read_int(sysfs::PPT_PL1);
    auto v2 = sysfs::read_int(sysfs::PPT_PL2);
    auto v3 = sysfs::read_int(sysfs::PPT_PL3);
    l.pl1 = static_cast<int>(v1.value_or(0));
    l.pl2 = static_cast<int>(v2.value_or(0));
    l.pl3 = static_cast<int>(v3.value_or(0));
    return l;
}

std::vector<std::string> validate(int pl1, int pl2, int pl3) {
    std::vector<std::string> errors;
    if (pl1 < PL1_RANGE.min || pl1 > PL1_RANGE.max)
        errors.push_back("PL1 must be " + std::to_string(PL1_RANGE.min) + "-" + std::to_string(PL1_RANGE.max) + "W, got " + std::to_string(pl1));
    if (pl2 < PL2_RANGE.min || pl2 > PL2_RANGE.max)
        errors.push_back("PL2 must be " + std::to_string(PL2_RANGE.min) + "-" + std::to_string(PL2_RANGE.max) + "W, got " + std::to_string(pl2));
    if (pl3 < PL3_RANGE.min || pl3 > PL3_RANGE.max)
        errors.push_back("PL3 must be " + std::to_string(PL3_RANGE.min) + "-" + std::to_string(PL3_RANGE.max) + "W, got " + std::to_string(pl3));
    if (pl1 > pl2)
        errors.push_back("PL1 (" + std::to_string(pl1) + ") must be <= PL2 (" + std::to_string(pl2) + ")");
    if (pl2 > pl3)
        errors.push_back("PL2 (" + std::to_string(pl2) + ") must be <= PL3 (" + std::to_string(pl3) + ")");
    return errors;
}

bool set_pl1(int value) { return sysfs::write_int(sysfs::PPT_PL1, value); }
bool set_pl2(int value) { return sysfs::write_int(sysfs::PPT_PL2, value); }
bool set_pl3(int value) { return sysfs::write_int(sysfs::PPT_PL3, value); }

bool set_all(int pl1, int pl2, int pl3) {
    bool ok = true;
    if (!set_pl1(pl1)) ok = false;
    if (!set_pl2(pl2)) ok = false;
    if (!set_pl3(pl3)) ok = false;
    return ok;
}

bool set_all_with_fan(int pl1, int pl2, int pl3) {
    // On many ASUS ROG models (~30+), the BIOS ACPI SPLX method
    // silently discards PPT writes unless FANM=4 (custom fan mode).
    // This function ensures a custom fan curve is active before writing PPT.
    std::string cpu_mode = fan::get_mode(1);
    std::string gpu_mode = fan::get_mode(2);

    bool need_activate = (cpu_mode != "custom" && gpu_mode != "custom");

    if (need_activate) {
        // Enable custom mode on CPU fan with current curve
        // (writing enable=1 alone won't set FANM=4; we need to re-apply the curve)
        auto cpu_curve = fan::get_curve(1);
        // Fix zero temps: the kernel may return 0 for default curves
        bool has_zero_temps = false;
        for (int i = 0; i < 8; i++) {
            if (cpu_curve[i].temp == 0) { has_zero_temps = true; break; }
        }
        if (has_zero_temps) {
            // Synthesize a temp ramp for the default curve
            int temps[] = {30, 40, 50, 60, 70, 80, 90, 100};
            for (int i = 0; i < 8; i++) {
                if (cpu_curve[i].temp == 0) cpu_curve[i].temp = temps[i];
            }
        }
        if (!fan::set_curve(1, cpu_curve)) {
            std::cerr << "  Warning: failed to activate CPU fan curve for PPT" << std::endl;
        }
    }

    return set_all(pl1, pl2, pl3);
}

bool reset_defaults() {
    return set_all(PL1_RANGE.def, PL2_RANGE.def, PL3_RANGE.def);
}

void cmd_show() {
    auto l = get_ppt();
    std::cout << "PPT Power Limits:" << std::endl;
    std::cout << "  PL1 (SPL):   " << l.pl1 << " W  [" << PL1_RANGE.min << "-" << PL1_RANGE.max << ", default " << PL1_RANGE.def << "]" << std::endl;
    std::cout << "  PL2 (SPPT):  " << l.pl2 << " W  [" << PL2_RANGE.min << "-" << PL2_RANGE.max << ", default " << PL2_RANGE.def << "]" << std::endl;
    std::cout << "  PL3 (fPPT):  " << l.pl3 << " W  [" << PL3_RANGE.min << "-" << PL3_RANGE.max << ", default " << PL3_RANGE.def << "]" << std::endl;
}

void cmd_set(int pl1, int pl2, int pl3, bool has_pl1, bool has_pl2, bool has_pl3) {
    auto current = get_ppt();
    int new_pl1 = has_pl1 ? pl1 : current.pl1;
    int new_pl2 = has_pl2 ? pl2 : current.pl2;
    int new_pl3 = has_pl3 ? pl3 : current.pl3;

    auto errors = validate(new_pl1, new_pl2, new_pl3);
    if (!errors.empty()) {
        std::cerr << "Validation errors:" << std::endl;
        for (auto& e : errors) std::cerr << "  - " << e << std::endl;
        return;
    }

    if (has_pl1 && !set_pl1(new_pl1)) { std::cerr << "Failed to set PL1 (permission denied?)" << std::endl; return; }
    if (has_pl2 && !set_pl2(new_pl2)) { std::cerr << "Failed to set PL2 (permission denied?)" << std::endl; return; }
    if (has_pl3 && !set_pl3(new_pl3)) { std::cerr << "Failed to set PL3 (permission denied?)" << std::endl; return; }

    // Readback verification
    auto verify = get_ppt();
    std::cout << "PPT set successfully:" << std::endl;
    std::cout << "  PL1: " << verify.pl1 << " W" << std::endl;
    std::cout << "  PL2: " << verify.pl2 << " W" << std::endl;
    std::cout << "  PL3: " << verify.pl3 << " W" << std::endl;
}

void cmd_reset() {
    if (reset_defaults()) {
        std::cout << "PPT reset to defaults:" << std::endl;
        std::cout << "  PL1: " << PL1_RANGE.def << " W" << std::endl;
        std::cout << "  PL2: " << PL2_RANGE.def << " W" << std::endl;
        std::cout << "  PL3: " << PL3_RANGE.def << " W" << std::endl;
    } else {
        std::cerr << "Failed to reset PPT (permission denied?)" << std::endl;
    }
}

} // namespace ppt

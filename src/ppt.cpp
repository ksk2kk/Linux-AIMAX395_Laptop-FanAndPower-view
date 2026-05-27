#include "ppt.hpp"
#include "sysfs.hpp"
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

bool set_pl1(int value) {
    // Write to both armoury firmware-attributes and asus-nb-wmi paths.
    // On different ASUS models, one backend or the other may be the one that
    // actually reaches the EC. At least one must succeed.
    bool ok = false;
    if (sysfs::path_exists(sysfs::PPT_PL1) && sysfs::write_int(sysfs::PPT_PL1, value))
        ok = true;
    if (sysfs::path_exists(sysfs::PPT_PL1_WMI)) {
        if (sysfs::write_int(sysfs::PPT_PL1_WMI, value))
            ok = true;
    }
    return ok;
}

bool set_pl2(int value) {
    bool ok = false;
    if (sysfs::path_exists(sysfs::PPT_PL2) && sysfs::write_int(sysfs::PPT_PL2, value))
        ok = true;
    if (sysfs::path_exists(sysfs::PPT_PL2_WMI)) {
        if (sysfs::write_int(sysfs::PPT_PL2_WMI, value))
            ok = true;
        // Also write to platform_sppt (some BIOSes use this for SPPT)
        if (sysfs::path_exists(sysfs::PPT_PLATFORM_SPPT_WMI))
            sysfs::write_int(sysfs::PPT_PLATFORM_SPPT_WMI, value);
    }
    return ok;
}

bool set_pl3(int value) {
    bool ok = false;
    if (sysfs::path_exists(sysfs::PPT_PL3) && sysfs::write_int(sysfs::PPT_PL3, value))
        ok = true;
    if (sysfs::path_exists(sysfs::PPT_PL3_WMI)) {
        if (sysfs::write_int(sysfs::PPT_PL3_WMI, value))
            ok = true;
        // Also write to apu_sppt (some BIOSes use this for fPPT)
        if (sysfs::path_exists(sysfs::PPT_APU_SPPT_WMI))
            sysfs::write_int(sysfs::PPT_APU_SPPT_WMI, value);
    }
    return ok;
}

bool set_all(int pl1, int pl2, int pl3) {
    bool ok = true;
    if (!set_pl1(pl1)) ok = false;
    if (!set_pl2(pl2)) ok = false;
    if (!set_pl3(pl3)) ok = false;
    return ok;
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

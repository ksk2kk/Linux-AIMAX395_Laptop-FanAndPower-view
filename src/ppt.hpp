#pragma once
#include <string>
#include <vector>

struct PPTLimits {
    int pl1 = 0;  // SPL: 28-80W
    int pl2 = 0;  // SPPT: 32-92W
    int pl3 = 0;  // fPPT: 45-93W
};

struct PPTRange {
    int min;
    int max;
    int def;
};

inline const PPTRange PL1_RANGE = {28, 80, 60};
inline const PPTRange PL2_RANGE = {32, 92, 75};
inline const PPTRange PL3_RANGE = {45, 93, 86};

namespace ppt {

PPTLimits get_ppt();
std::vector<std::string> validate(int pl1, int pl2, int pl3);
bool set_pl1(int value);
bool set_pl2(int value);
bool set_pl3(int value);
bool set_all(int pl1, int pl2, int pl3);
bool set_all_with_fan(int pl1, int pl2, int pl3);
bool reset_defaults();

void cmd_show();
void cmd_set(int pl1, int pl2, int pl3, bool has_pl1, bool has_pl2, bool has_pl3);
void cmd_reset();

} // namespace ppt

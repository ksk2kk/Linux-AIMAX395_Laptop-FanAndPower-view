#pragma once
#include <string>

namespace cpu {

std::string get_governor();
bool set_governor(const std::string& gov);
bool get_boost();
bool set_boost(bool enabled);
std::string get_epp();
bool set_epp(const std::string& epp);
int get_avg_freq_mhz();
int get_num_cpus();

void cmd_show();
void cmd_governor(const std::string& gov);
void cmd_boost(const std::string& state);

} // namespace cpu

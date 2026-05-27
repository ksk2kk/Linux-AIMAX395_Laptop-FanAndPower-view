#pragma once
#include <string>
#include <vector>
#include <array>

struct FanCurvePoint {
    int temp;  // degrees C
    int pwm;   // 0-255
};

using FanCurve = std::array<FanCurvePoint, 8>;

namespace fan {

void init(const std::string& hwmon_fan, const std::string& hwmon_curve);

int get_cpu_rpm();
int get_gpu_rpm();
FanCurve get_curve(int fan_id); // 1=CPU, 2=GPU
bool set_curve(int fan_id, const FanCurve& curve);
bool set_pwm(int fan_id, int pwm);  // Scale curve to cap at given PWM value
std::string get_mode(int fan_id); // "auto" or "custom"
bool set_mode(int fan_id, const std::string& mode);

FanCurve parse_curve(const std::string& input);
std::vector<std::string> validate_curve(const FanCurve& curve);

void cmd_show();
void cmd_curve(const std::string& target, const std::string& curve_str);
void cmd_mode(const std::string& mode, const std::string& target);

} // namespace fan

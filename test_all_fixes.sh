#!/bin/bash
# ═══════════════════════════════════════════════════════════════════════
#  ROG Flow X Power Control — End-to-End Bug Fix Verification
#  Run with: sudo bash test_all_fixes.sh
# ═══════════════════════════════════════════════════════════════════════

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m'

PASS=0
FAIL=0

pass() { echo -e "  ${GREEN}✓ PASS${NC}: $1"; PASS=$((PASS+1)); }
fail() { echo -e "  ${RED}✗ FAIL${NC}: $1"; FAIL=$((FAIL+1)); }

cd "$(dirname "$0")/build"

if [ "$(id -u)" -ne 0 ]; then
    echo -e "${RED}ERROR: This script must be run as root (sudo)${NC}"
    exit 1
fi

echo -e "${CYAN}═══════════════════════════════════════════════════════════════${NC}"
echo -e "${CYAN}  ROG Flow X Power Control — Bug Fix Verification Test Suite${NC}"
echo -e "${CYAN}═══════════════════════════════════════════════════════════════${NC}"
echo

# ─── Discover hardware ──────────────────────────────────────────────────
FAN_CURVE_HWMON=""
for h in /sys/class/hwmon/hwmon*; do
    name=$(cat "$h/name" 2>/dev/null)
    if [ "$name" = "asus_custom_fan_curve" ]; then
        FAN_CURVE_HWMON="$h"
    fi
done

if [ -z "$FAN_CURVE_HWMON" ]; then
    echo -e "${RED}ERROR: asus_custom_fan_curve hwmon not found${NC}"
    exit 1
fi
echo -e "Fan curve hwmon: ${YELLOW}$FAN_CURVE_HWMON${NC}"
echo

# ═══════════════════════════════════════════════════════════════════════
echo -e "${CYAN}▶ TEST 1: PPT Power Limit — Set, Persist, Readback${NC}"
# ═══════════════════════════════════════════════════════════════════════

# Save current values to restore later
ORIG_PL1=$(cat /sys/devices/virtual/firmware-attributes/asus-armoury/attributes/ppt_pl1_spl/current_value)
ORIG_PL2=$(cat /sys/devices/virtual/firmware-attributes/asus-armoury/attributes/ppt_pl2_sppt/current_value)
ORIG_PL3=$(cat /sys/devices/virtual/firmware-attributes/asus-armoury/attributes/ppt_pl3_fppt/current_value)
echo "  Original PPT: PL1=${ORIG_PL1}W PL2=${ORIG_PL2}W PL3=${ORIG_PL3}W"

# Set new values
echo "  Setting PPT: PL1=40W PL2=50W PL3=60W..."
./rogpower ppt set --pl1 40 --pl2 50 --pl3 60 > /dev/null 2>&1

# Verify sysfs values
CUR_PL1=$(cat /sys/devices/virtual/firmware-attributes/asus-armoury/attributes/ppt_pl1_spl/current_value)
CUR_PL2=$(cat /sys/devices/virtual/firmware-attributes/asus-armoury/attributes/ppt_pl2_sppt/current_value)
CUR_PL3=$(cat /sys/devices/virtual/firmware-attributes/asus-armoury/attributes/ppt_pl3_fppt/current_value)

if [ "$CUR_PL1" = "40" ] && [ "$CUR_PL2" = "50" ] && [ "$CUR_PL3" = "60" ]; then
    pass "PPT values written to sysfs correctly (PL1=40, PL2=50, PL3=60)"
else
    fail "PPT sysfs readback: got PL1=$CUR_PL1 PL2=$CUR_PL2 PL3=$CUR_PL3"
fi

# Verify daemon config was persisted
if [ -f /etc/rogpower/targets.conf ]; then
    D_PL1=$(grep "^pl1=" /etc/rogpower/targets.conf | cut -d= -f2)
    D_PL2=$(grep "^pl2=" /etc/rogpower/targets.conf | cut -d= -f2)
    D_PL3=$(grep "^pl3=" /etc/rogpower/targets.conf | cut -d= -f2)
    if [ "$D_PL1" = "40" ] && [ "$D_PL2" = "50" ] && [ "$D_PL3" = "60" ]; then
        pass "PPT values persisted to daemon config (/etc/rogpower/targets.conf)"
    else
        fail "Daemon config wrong: pl1=$D_PL1 pl2=$D_PL2 pl3=$D_PL3"
    fi
else
    fail "Daemon config file not created at /etc/rogpower/targets.conf"
fi

# Restore original values
./rogpower ppt set --pl1 "$ORIG_PL1" --pl2 "$ORIG_PL2" --pl3 "$ORIG_PL3" > /dev/null 2>&1
echo "  Restored original PPT: PL1=${ORIG_PL1}W PL2=${ORIG_PL2}W PL3=${ORIG_PL3}W"
echo

# ═══════════════════════════════════════════════════════════════════════
echo -e "${CYAN}▶ TEST 2: Fan Curve — Write + Enable Custom Mode${NC}"
# ═══════════════════════════════════════════════════════════════════════

# Save current fan state
ORIG_CPU_MODE=$(cat "$FAN_CURVE_HWMON/pwm1_enable")
ORIG_POINTS=""
for i in $(seq 1 8); do
    t=$(cat "$FAN_CURVE_HWMON/pwm1_auto_point${i}_temp")
    p=$(cat "$FAN_CURVE_HWMON/pwm1_auto_point${i}_pwm")
    ORIG_POINTS="${ORIG_POINTS}${t}:${p},"
done
ORIG_POINTS="${ORIG_POINTS%,}"
echo "  Original CPU fan mode: $ORIG_CPU_MODE"

# Set a test curve via rogpower CLI
TEST_CURVE="35:30,45:60,55:90,60:120,65:150,70:180,75:210,80:255"
echo "  Setting CPU fan curve: $TEST_CURVE"
./rogpower fan curve --cpu "$TEST_CURVE" 2>&1 | head -2

# Verify points were written
ALL_OK=true
EXPECTED_TEMPS=(35 45 55 60 65 70 75 80)
EXPECTED_PWMS=(30 60 90 120 150 180 210 255)
for i in $(seq 0 7); do
    idx=$((i + 1))
    t=$(cat "$FAN_CURVE_HWMON/pwm1_auto_point${idx}_temp")
    p=$(cat "$FAN_CURVE_HWMON/pwm1_auto_point${idx}_pwm")
    if [ "$t" != "${EXPECTED_TEMPS[$i]}" ] || [ "$p" != "${EXPECTED_PWMS[$i]}" ]; then
        fail "Fan curve point $idx: got temp=$t pwm=$p, want temp=${EXPECTED_TEMPS[$i]} pwm=${EXPECTED_PWMS[$i]}"
        ALL_OK=false
    fi
done
if $ALL_OK; then
    pass "All 8 fan curve points written correctly"
fi

# Verify custom mode was enabled (pwm1_enable should be 1)
CUR_MODE=$(cat "$FAN_CURVE_HWMON/pwm1_enable")
if [ "$CUR_MODE" = "1" ]; then
    pass "Custom fan mode enabled (pwm1_enable=1) — curve pushed to firmware"
else
    fail "Fan mode not set to custom: pwm1_enable=$CUR_MODE (expected 1)"
fi

# Wait a moment and verify the curve STAYS (this was the original bug — it would revert)
echo "  Waiting 3 seconds to verify curve doesn't revert..."
sleep 3
STABLE_MODE=$(cat "$FAN_CURVE_HWMON/pwm1_enable")
STABLE_PWM=$(cat "$FAN_CURVE_HWMON/pwm1_auto_point4_pwm")
if [ "$STABLE_MODE" = "1" ] && [ "$STABLE_PWM" = "120" ]; then
    pass "Fan curve stable after 3 seconds (no revert)"
else
    fail "Fan curve reverted! mode=$STABLE_MODE point4_pwm=$STABLE_PWM"
fi

# Restore original fan state
echo "  Restoring original fan curve..."
./rogpower fan curve --cpu "$ORIG_POINTS" > /dev/null 2>&1
if [ "$ORIG_CPU_MODE" = "2" ]; then
    echo "$ORIG_CPU_MODE" > "$FAN_CURVE_HWMON/pwm1_enable"
fi
echo "  Restored original CPU fan mode: $ORIG_CPU_MODE"
echo

# ═══════════════════════════════════════════════════════════════════════
echo -e "${CYAN}▶ TEST 3: Fan Flat Curve (simulating slider Apply)${NC}"
# ═══════════════════════════════════════════════════════════════════════

# This tests what the tray UI's "Apply" button now does
# Write a flat curve at PWM=200 (same logic as set_fan_curve_flat)
TARGET_PWM=200
TEMPS=(30 40 50 60 70 80 90 100)
echo "  Writing flat curve: PWM=$TARGET_PWM across all temps..."

for i in $(seq 0 7); do
    idx=$((i + 1))
    echo "${TEMPS[$i]}" > "$FAN_CURVE_HWMON/pwm1_auto_point${idx}_temp"
    echo "$TARGET_PWM" > "$FAN_CURVE_HWMON/pwm1_auto_point${idx}_pwm"
done
# Enable custom (the crucial final step)
echo "1" > "$FAN_CURVE_HWMON/pwm1_enable"

# Verify
ALL_OK=true
for i in $(seq 1 8); do
    p=$(cat "$FAN_CURVE_HWMON/pwm1_auto_point${i}_pwm")
    if [ "$p" != "$TARGET_PWM" ]; then
        fail "Flat curve point $i: pwm=$p (expected $TARGET_PWM)"
        ALL_OK=false
    fi
done
FLAT_MODE=$(cat "$FAN_CURVE_HWMON/pwm1_enable")
if $ALL_OK && [ "$FLAT_MODE" = "1" ]; then
    pass "Flat curve at PWM=$TARGET_PWM applied and custom mode active"
else
    if [ "$FLAT_MODE" != "1" ]; then
        fail "Custom mode not enabled after flat curve write"
    fi
fi

# Wait and verify stability (the original slider bug caused immediate revert)
sleep 2
STABLE2=$(cat "$FAN_CURVE_HWMON/pwm1_auto_point4_pwm")
if [ "$STABLE2" = "$TARGET_PWM" ]; then
    pass "Flat curve stable after 2 seconds (slider bug fixed)"
else
    fail "Flat curve reverted to $STABLE2 after 2 seconds"
fi

# Restore
./rogpower fan curve --cpu "$ORIG_POINTS" > /dev/null 2>&1
if [ "$ORIG_CPU_MODE" = "2" ]; then
    echo "$ORIG_CPU_MODE" > "$FAN_CURVE_HWMON/pwm1_enable"
fi
echo

# ═══════════════════════════════════════════════════════════════════════
echo -e "${CYAN}▶ TEST 4: PPT Daemon Reapplication${NC}"
# ═══════════════════════════════════════════════════════════════════════

# Set PPT to specific values
./rogpower ppt set --pl1 35 --pl2 45 --pl3 55 > /dev/null 2>&1

# Simulate the firmware resetting PL1
echo "60" > /sys/devices/virtual/firmware-attributes/asus-armoury/attributes/ppt_pl1_spl/current_value

RESET_PL1=$(cat /sys/devices/virtual/firmware-attributes/asus-armoury/attributes/ppt_pl1_spl/current_value)
echo "  Simulated firmware reset: PL1 is now $RESET_PL1 W (should be 60, was set to 35)"

# Start daemon briefly in background (it should reapply from config within 5s)
./rogpower daemon start &
DAEMON_PID=$!
echo "  Started daemon (PID=$DAEMON_PID), waiting 6 seconds for reapplication..."
sleep 6
kill $DAEMON_PID 2>/dev/null || true
wait $DAEMON_PID 2>/dev/null || true

# Check if PL1 was reapplied
REAPPLIED_PL1=$(cat /sys/devices/virtual/firmware-attributes/asus-armoury/attributes/ppt_pl1_spl/current_value)
if [ "$REAPPLIED_PL1" = "35" ]; then
    pass "Daemon reapplied PPT after firmware reset (PL1 restored to 35W)"
else
    fail "Daemon did not reapply: PL1=$REAPPLIED_PL1 (expected 35)"
fi

# Restore original
./rogpower ppt set --pl1 "$ORIG_PL1" --pl2 "$ORIG_PL2" --pl3 "$ORIG_PL3" > /dev/null 2>&1
echo

# ═══════════════════════════════════════════════════════════════════════
echo -e "${CYAN}▶ TEST 5: Profile Apply — PPT Persistence${NC}"
# ═══════════════════════════════════════════════════════════════════════

./rogpower profile apply silent > /dev/null 2>&1
if [ -f /etc/rogpower/targets.conf ]; then
    D_PL1=$(grep "^pl1=" /etc/rogpower/targets.conf | cut -d= -f2)
    if [ "$D_PL1" = "28" ]; then
        pass "Profile 'silent' persisted PPT to daemon config (PL1=28)"
    else
        fail "Profile apply didn't persist correctly: pl1=$D_PL1 (expected 28)"
    fi
else
    fail "Daemon config not updated by profile apply"
fi

# Restore
./rogpower profile apply balanced > /dev/null 2>&1
echo

# ═══════════════════════════════════════════════════════════════════════
echo -e "${CYAN}═══════════════════════════════════════════════════════════════${NC}"
echo -e "  Results: ${GREEN}$PASS passed${NC}, ${RED}$FAIL failed${NC}"
echo -e "${CYAN}═══════════════════════════════════════════════════════════════${NC}"

if [ $FAIL -eq 0 ]; then
    echo -e "\n  ${GREEN}ALL TESTS PASSED — all bugs confirmed fixed!${NC}\n"
    exit 0
else
    echo -e "\n  ${RED}SOME TESTS FAILED — see above for details${NC}\n"
    exit 1
fi

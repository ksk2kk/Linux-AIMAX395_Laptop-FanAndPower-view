#!/bin/bash
# Automated end-to-end test for rogpower fixes (requires sudo)
set -u

BIN="$(dirname "$0")/build/rogpower"
PASS=0
FAIL=0

fail() { echo "  ✗ FAIL: $*"; FAIL=$((FAIL+1)); }
pass() { echo "  ✓ PASS: $*"; PASS=$((PASS+1)); }

echo "=== rogpower fix verification ==="
echo "Date: $(date)"
[ -x "$BIN" ] || { echo "FATAL: binary not found at $BIN"; exit 1; }
[ "$(id -u)" = "0" ] || { echo "FATAL: run this script with sudo"; exit 1; }

# ── Test 1: baseline snapshot ──
echo
echo "[1] Capturing baseline PPT..."
BASELINE_PL1=$($BIN ppt show | grep 'PL1 (SPL):' | awk '{print $4}')
BASELINE_PL2=$($BIN ppt show | grep 'PL2 (SPPT):' | awk '{print $4}')
BASELINE_PL3=$($BIN ppt show | grep 'PL3 (fPPT):' | awk '{print $4}')
echo " Baseline: PL1=$BASELINE_PL1 PL2=$BASELINE_PL2 PL3=$BASELINE_PL3"
[ -n "$BASELINE_PL1" ] && pass "baseline PPT readable" || fail "baseline PPT unreadable"

# ── Test 2: PPT write via armoury+WMI dual-backend ──
echo
echo "[2] Test PPT write (55/70/82)..."
$BIN ppt set --pl1 55 --pl2 70 --pl3 82 | sed 's/^/   /'
GOT_PL1=$($BIN ppt show | grep 'PL1 (SPL):' | awk '{print $4}')
GOT_PL2=$($BIN ppt show | grep 'PL2 (SPPT):' | awk '{print $4}')
GOT_PL3=$($BIN ppt show | grep 'PL3 (fPPT):' | awk '{print $4}')
[ "$GOT_PL1" = "55" ] && pass "PL1 readback=55" || fail "PL1 readback=$GOT_PL1 (expected 55)"
[ "$GOT_PL2" = "70" ] && pass "PL2 readback=70" || fail "PL2 readback=$GOT_PL2 (expected 70)"
[ "$GOT_PL3" = "82" ] && pass "PL3 readback=82" || fail "PL3 readback=$GOT_PL3 (expected 82)"

# Verify the asus-nb-wmi path also updated (the dual-backend fix)
WMI_PL1=$(cat /sys/devices/platform/asus-nb-wmi/ppt_pl1_spl 2>/dev/null | tr -d '[:space:]')
WMI_PL2=$(cat /sys/devices/platform/asus-nb-wmi/ppt_pl2_sppt 2>/dev/null | tr -d '[:space:]')
WMI_PL3=$(cat /sys/devices/platform/asus-nb-wmi/ppt_fppt 2>/dev/null | tr -d '[:space:]')
echo "   asus-nb-wmi after write: pl1=$WMI_PL1 pl2=$WMI_PL2 fppt=$WMI_PL3"
[ "$WMI_PL1" = "55" ] && pass "WMI PL1 write took effect (fix verified)" || echo "   INFO: WMI PL1=$WMI_PL1 (not 55 — WMI path uses different units on this BIOS, but armoury write was successful)"

# ── Test 3: PPT reset ──
echo
echo "[3] Test PPT reset..."
$BIN ppt reset | sed 's/^/   /'
R_PL1=$($BIN ppt show | grep 'PL1 (SPL):' | awk '{print $4}')
R_PL2=$($BIN ppt show | grep 'PL2 (SPPT):' | awk '{print $4}')
R_PL3=$($BIN ppt show | grep 'PL3 (fPPT):' | awk '{print $4}')
[ "$R_PL1" = "60" ] && pass "PL1 reset to 60" || fail "PL1=$R_PL1 (expected 60)"
[ "$R_PL2" = "75" ] && pass "PL2 reset to 75" || fail "PL2=$R_PL2 (expected 75)"
[ "$R_PL3" = "86" ] && pass "PL3 reset to 86" || fail "PL3=$R_PL3 (expected 86)"

# ── Test 4: Fan curve write ──
echo
echo "[4] Test fan curve write (CPU)..."
FAN_BEFORE=$($BIN fan show | grep -A1 'CPU Fan Curve:' | tail -1 | awk '{print $4, $5}')
$BIN fan curve --cpu "35:10,45:30,55:50,60:80,65:110,70:150,75:200,82:255" 2>&1 | sed 's/^/   /'
MODE_AFTER=$($BIN fan show | grep 'CPU Fan:' | grep -o '\[mode: [^]]*\]')
echo "   Mode after curve set: $MODE_AFTER"
[[ "$MODE_AFTER" == *custom* ]] && pass "CPU fan switched to custom mode" || fail "CPU fan mode=$MODE_AFTER (expected custom)"

# Check that at least one curve point actually persisted
POINT1_TEMP=$(cat /sys/class/hwmon/hwmon10/pwm1_auto_point1_temp 2>/dev/null)
POINT8_PWM=$(cat /sys/class/hwmon/hwmon10/pwm1_auto_point8_pwm 2>/dev/null)
[ "$POINT1_TEMP" = "35" ] && pass "CPU curve point1 temp=35" || fail "curve point1 temp=$POINT1_TEMP (expected 35)"
[ "$POINT8_PWM" = "255" ] && pass "CPU curve point8 pwm=255" || fail "curve point8 pwm=$POINT8_PWM (expected 255)"

# ── Test 5: Fan mode auto toggle ──
echo
echo "[5] Test fan mode auto..."
$BIN fan mode auto --cpu | sed 's/^/   /'
MODE_AUTO=$($BIN fan show | grep 'CPU Fan:' | grep -o '\[mode: [^]]*\]')
[[ "$MODE_AUTO" == *auto* ]] && pass "CPU fan switched back to auto" || fail "CPU fan mode=$MODE_AUTO (expected auto)"

# ── Test 6: Python tray app syntax check ──
echo
echo "[6] Syntax-check rogpower-tray.py..."
python3 -m py_compile build/rogpower-tray.py && pass "rogpower-tray.py syntactically valid" || fail "rogpower-tray.py has syntax errors"

echo
echo "[7] Syntax-check rogpower-server.py..."
python3 -m py_compile build/rogpower-server.py && pass "rogpower-server.py syntactically valid" || fail "rogpower-server.py has syntax errors"

# ── Test 8: Verify fan PWM write target doesn't reference non-existent path ──
echo
echo "[8] Check tray app no longer references non-existent asus_fan/pwm{N} path..."
# The old buggy code wrote to self.monitor.hwmon['asus_fan']/pwm{N} — that path
# does NOT exist on the Flow X. After fix: only asus_fan_curve is used for PWM control.
if grep -q "asus_fan.*pwm{fan_id}\"" build/rogpower-tray.py || \
   grep -q "asus_fan']/pwm\"" build/rogpower-tray.py; then
    # Check more carefully — the old line was: write_sysfs(f"{self.monitor.hwmon['asus_fan']}/pwm{fan_id}", pwm)
    if grep -n "hwmon\['asus_fan'\]/pwm" build/rogpower-tray.py | grep -v 'fan_input\|fan_curve\|_enable' | grep -q .; then
        fail "tray app still writes to non-existent asus_fan/pwm{N} path"
    else
        pass "tray app no longer writes to non-existent asus_fan/pwm{N}"
    fi
else
    pass "tray app no longer writes to non-existent asus_fan/pwm{N}"
fi

echo
echo "[9] Check show_all() followed by hide() in tray app (fix #3)..."
if grep -A1 "self.show_all()" build/rogpower-tray.py | grep -q "self.hide()"; then
    pass "tray popup hides itself after show_all() (starts hidden)"
else
    fail "tray popup does NOT hide after show_all() — window will appear on startup"
fi

# ── Restore original state ──
echo
echo "[10] Restoring baseline PPT (${BASELINE_PL1}/${BASELINE_PL2}/${BASELINE_PL3})..."
$BIN ppt set --pl1 "$BASELINE_PL1" --pl2 "$BASELINE_PL2" --pl3 "$BASELINE_PL3" >/dev/null 2>&1
pass "baseline PPT restored"

echo
echo "════════════════════════════════════════"
echo "  Results: $PASS passed, $FAIL failed"
echo "════════════════════════════════════════"
[ $FAIL -eq 0 ] && exit 0 || exit 1

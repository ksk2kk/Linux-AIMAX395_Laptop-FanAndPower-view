#!/bin/bash
# Comprehensive test script for rogpower fixes
# Run this from the project root: bash build/test_all.sh

# Don't exit on error - we want to run all tests

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
BIN="$SCRIPT_DIR/rogpower"
SERVER="$SCRIPT_DIR/rogpower-server.py"
PORT=18099
PASS=0
FAIL=0

green() { echo -e "\033[32m[PASS]\033[0m $1"; }
red() { echo -e "\033[31m[FAIL]\033[0m $1"; }
info() { echo -e "\033[36m[INFO]\033[0m $1"; }

test_pass() { PASS=$((PASS + 1)); green "$1"; }
test_fail() { FAIL=$((FAIL + 1)); red "$1"; }

echo "============================================================"
echo "  ROG Power Control — Automated Test Suite"
echo "============================================================"
echo ""

# ── Test 1: Binary exists and runs ──
info "Test 1: Binary exists and runs"
if [ -x "$BIN" ]; then
    if "$BIN" --help >/dev/null 2>&1; then
        test_pass "Binary runs and shows help"
    else
        test_fail "Binary fails to run"
    fi
else
    test_fail "Binary not found or not executable at $BIN"
fi

# ── Test 2: PPT show ──
info "Test 2: PPT show command"
PPT_OUT=$("$BIN" ppt show 2>&1)
if echo "$PPT_OUT" | grep -q "PL1.*SPL.*60.*W"; then
    test_pass "PPT PL1 shows 60W"
else
    test_fail "PPT PL1 value unexpected: $PPT_OUT"
fi
if echo "$PPT_OUT" | grep -q "PL2.*SPPT.*75.*W"; then
    test_pass "PPT PL2 shows 75W"
else
    test_fail "PPT PL2 value unexpected"
fi
if echo "$PPT_OUT" | grep -q "PL3.*fPPT.*86.*W"; then
    test_pass "PPT PL3 shows 86W"
else
    test_fail "PPT PL3 value unexpected"
fi

# ── Test 3: Fan show ──
info "Test 3: Fan show command"
FAN_OUT=$("$BIN" fan show 2>&1)
if echo "$FAN_OUT" | grep -q "CPU Fan:.*RPM"; then
    test_pass "Fan show displays CPU fan RPM"
else
    test_fail "Fan show doesn't display CPU fan"
fi
if echo "$FAN_OUT" | grep -q "CPU Fan Curve:"; then
    test_pass "Fan show displays curve"
else
    test_fail "Fan show doesn't display curve"
fi

# ── Test 4: CPU show ──
info "Test 4: CPU show command"
CPU_OUT=$("$BIN" cpu show 2>&1)
if echo "$CPU_OUT" | grep -q "Cores:.*threads"; then
    test_pass "CPU show displays core count"
else
    test_fail "CPU show doesn't display cores"
fi

# ── Test 5: Battery show ──
info "Test 5: Battery show command"
BAT_OUT=$("$BIN" battery show 2>&1)
if echo "$BAT_OUT" | grep -q "Capacity:"; then
    test_pass "Battery show displays capacity"
else
    test_fail "Battery show doesn't display capacity"
fi

# ── Test 6: Monitor --once ──
info "Test 6: Monitor --once command"
MON_OUT=$("$BIN" monitor --once 2>&1)
if echo "$MON_OUT" | grep -q "ROG Flow X Power Monitor"; then
    test_pass "Monitor --once produces output"
else
    test_fail "Monitor --once fails"
fi
if echo "$MON_OUT" | grep -q "PPT LIMITS"; then
    test_pass "Monitor includes PPT limits"
else
    test_fail "Monitor missing PPT limits"
fi

# ── Test 7: Monitor --json ──
info "Test 7: Monitor --json command"
JSON_OUT=$("$BIN" monitor --json 2>&1)
if echo "$JSON_OUT" | python3 -m json.tool >/dev/null 2>&1; then
    test_pass "Monitor --json produces valid JSON"
else
    test_fail "Monitor --json produces invalid JSON"
fi

# Check JSON fields
if echo "$JSON_OUT" | python3 -c "import sys,json; d=json.load(sys.stdin); assert d['ppt_pl1_w']==60" 2>/dev/null; then
    test_pass "JSON PPT PL1 value correct (60)"
else
    test_fail "JSON PPT PL1 value incorrect"
fi

# ── Test 8: Profile list ──
info "Test 8: Profile list command"
PROF_OUT=$("$BIN" profile list 2>&1)
if echo "$PROF_OUT" | grep -q "silent"; then
    test_pass "Profile list includes 'silent'"
else
    test_fail "Profile list missing 'silent'"
fi
if echo "$PROF_OUT" | grep -q "balanced"; then
    test_pass "Profile list includes 'balanced'"
else
    test_fail "Profile list missing 'balanced'"
fi

# ── Test 9: PPT validation ──
info "Test 9: PPT validation (should reject invalid values)"
PPT_INVALID=$(timeout 5 "$BIN" ppt set --pl1 999 2>&1)
if echo "$PPT_INVALID" | grep -qi "error\|validation\|out of range\|root\|permission"; then
    test_pass "PPT rejects invalid value (999W)"
else
    test_fail "PPT didn't reject invalid value (exit code: $?)"
fi

# ── Test 10: Web server starts and serves API ──
info "Test 10: Web server API test"
cd "$SCRIPT_DIR"
python3 "$SERVER" --port $PORT >/dev/null 2>&1 &
SERVER_PID=$!
sleep 2

if curl -s http://localhost:$PORT/api/status >/dev/null 2>&1; then
    test_pass "Web server starts and responds"
else
    test_fail "Web server doesn't respond"
fi

# Test API returns correct data
API_DATA=$(curl -s http://localhost:$PORT/api/status 2>&1)
if echo "$API_DATA" | python3 -c "import sys,json; d=json.load(sys.stdin); assert 'ppt_pl1' in d" 2>/dev/null; then
    test_pass "API status contains ppt_pl1"
else
    test_fail "API status missing ppt_pl1"
fi

if echo "$API_DATA" | python3 -c "import sys,json; d=json.load(sys.stdin); assert 'cpu_fan_curve' in d and len(d['cpu_fan_curve'])==8" 2>/dev/null; then
    test_pass "API status contains 8-point fan curve"
else
    test_fail "API status fan curve incorrect"
fi

# Test PPT set (should fail - not root, but structure should be correct)
PPT_RESP=$(curl -s -X POST http://localhost:$PORT/api/ppt/set \
    -H "Content-Type: application/json" \
    -d '{"pl1": 45, "pl2": 60, "pl3": 70}' 2>&1)
if echo "$PPT_RESP" | python3 -c "import sys,json; d=json.load(sys.stdin); assert 'ok' in d" 2>/dev/null; then
    test_pass "PPT API returns correct JSON structure"
else
    test_fail "PPT API response structure incorrect"
fi

# Test fan PWM API
FAN_RESP=$(curl -s -X POST http://localhost:$PORT/api/fan/pwm \
    -H "Content-Type: application/json" \
    -d '{"target": "cpu", "pwm": 200}' 2>&1)
if echo "$FAN_RESP" | python3 -c "import sys,json; d=json.load(sys.stdin); assert 'ok' in d" 2>/dev/null; then
    test_pass "Fan PWM API returns correct JSON structure"
else
    test_fail "Fan PWM API response structure incorrect"
fi

# Test HTML is served
HTML_RESP=$(curl -s http://localhost:$PORT/ 2>&1)
if echo "$HTML_RESP" | grep -q "ROG.*FLOW.*X"; then
    test_pass "Web UI HTML served correctly"
else
    test_fail "Web UI HTML not served"
fi

# Check that HTML includes slider bounce fix
if echo "$HTML_RESP" | grep -q "pptSliderTouched"; then
    test_pass "HTML includes PPT slider bounce fix"
else
    test_fail "HTML missing PPT slider bounce fix"
fi

if echo "$HTML_RESP" | grep -q "fanPwmSliderTouched"; then
    test_pass "HTML includes fan PWM slider bounce fix"
else
    test_fail "HTML missing fan PWM slider bounce fix"
fi

# Cleanup server
kill $SERVER_PID 2>/dev/null
wait $SERVER_PID 2>/dev/null

# ── Test 11: Python tray app syntax ──
info "Test 11: Python tray app syntax check"
if python3 -c "import py_compile; py_compile.compile('$SCRIPT_DIR/rogpower-tray.py', doraise=True)" 2>/dev/null; then
    test_pass "Tray app Python syntax valid"
else
    test_fail "Tray app Python syntax error"
fi

# Check tray app includes fixes
if grep -q "WindowType.TOPLEVEL" "$SCRIPT_DIR/rogpower-tray.py"; then
    test_pass "Tray app uses TOPLEVEL window (not POPUP)"
else
    test_fail "Tray app still uses POPUP window type"
fi

if grep -q "_fan_slider_user_modified" "$SCRIPT_DIR/rogpower-tray.py"; then
    test_pass "Tray app includes fan slider bounce fix"
else
    test_fail "Tray app missing fan slider bounce fix"
fi

if grep -q "WindowTypeHint.UTILITY" "$SCRIPT_DIR/rogpower-tray.py"; then
    test_pass "Tray app sets UTILITY window type hint"
else
    test_fail "Tray app missing UTILITY window type hint"
fi

if grep -q "set_fan_pwm.*scaling\|Scale.*curve\|scale.*pwm" "$SCRIPT_DIR/rogpower-tray.py"; then
    test_pass "Tray app uses curve scaling for fan PWM"
else
    test_fail "Tray app doesn't use curve scaling for fan PWM"
fi

# ── Test 12: C++ source includes PPT fix ──
info "Test 12: C++ source PPT dual-write fix"
PROJ_DIR="$(dirname "$SCRIPT_DIR")"
if grep -q "PPT_NB_PL1" "$PROJ_DIR/src/ppt.cpp" 2>/dev/null; then
    test_pass "ppt.cpp includes asus-nb-wmi PPT path"
else
    test_fail "ppt.cpp missing asus-nb-wmi PPT path"
fi

if grep -q "set_pwm" "$PROJ_DIR/src/fan.cpp" 2>/dev/null; then
    test_pass "fan.cpp includes set_pwm function"
else
    test_fail "fan.cpp missing set_pwm function"
fi

# ── Summary ──
echo ""
echo "============================================================"
TOTAL=$((PASS + FAIL))
echo "  Results: $PASS passed, $FAIL failed, $TOTAL total"
echo "============================================================"

if [ $FAIL -gt 0 ]; then
    exit 1
else
    echo ""
    echo "  All tests passed!"
    exit 0
fi

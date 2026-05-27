#!/bin/bash
# Round 2 verification — fixes for markup errors, positioning, web launcher, fan PWM
set -u
cd "$(dirname "$0")"

PASS=0
FAIL=0
fail() { echo "  ✗ $*"; FAIL=$((FAIL+1)); }
pass() { echo "  ✓ $*"; PASS=$((PASS+1)); }

echo "=== Round 2 verification suite ==="
echo

echo "[1] Python syntax"
python3 -m py_compile build/rogpower-tray.py   && pass "tray syntax"   || fail "tray syntax error"
python3 -m py_compile build/rogpower-server.py && pass "server syntax" || fail "server syntax error"

echo
echo "[2] Pango markup validity — no <span class=...]>"
# GTK Pango markup does NOT support CSS class= — must use font_weight/foreground etc.
if grep -nE '<span class="[^"]+">' build/rogpower-tray.py; then
    fail "Found <span class=...> in tray app — invalid Pango markup"
else
    pass "No invalid <span class=...> markup"
fi

echo
echo "[3] Popup startup visibility — no show_all() in __init__"
# The popup must NOT auto-show. __init__ should not call show_all() at all
# (show_all only inside _toggle_popup).
if awk '/def __init__/,/^    def [^_]/' build/rogpower-tray.py | grep -q 'self\.show_all()\|self\.show()'; then
    fail "RogPopup.__init__ calls show/show_all — window will appear at startup"
else
    pass "RogPopup.__init__ does NOT call show_all"
fi

echo
echo "[4] Popup positioning — taskbar anchor logic"
if grep -q "anchor = \"top\"" build/rogpower-tray.py && \
   grep -q "anchor = \"bottom\"" build/rogpower-tray.py && \
   grep -q "px - popup_w // 2" build/rogpower-tray.py; then
    pass "Positioning uses top/bottom anchor + centered on mouse X"
else
    fail "Positioning logic broken — missing anchor or centering"
fi

echo
echo "[5] Web UI button launches server if not running"
if grep -q "def _do_open_web_ui" build/rogpower-tray.py && \
   grep -q 'connect_ex(("127.0.0.1", 8080))' build/rogpower-tray.py && \
   grep -q "rogpower-server.py" build/rogpower-tray.py; then
    pass "Web UI button: checks port 8080 + spawns server"
else
    fail "Web UI button missing server-launch logic"
fi

echo
echo "[6] Fan PWM write — flat curve via asus_custom_fan_curve"
if grep -q "pwm{fan_id}_auto_point{idx}_temp" build/rogpower-tray.py && \
   grep -q "pwm{fan_id}_enable.*1" build/rogpower-tray.py; then
    pass "set_fan_pwm writes flat curve + enables custom mode"
else
    fail "set_fan_pwm fan curve logic incomplete"
fi

echo
echo "[7] Fan PWM readback verification"
if grep -q "pwm{fan_id}_auto_point4_pwm" build/rogpower-tray.py; then
    pass "set_fan_pwm reads back curve to verify write took effect"
else
    fail "set_fan_pwm doesn't verify readback"
fi

echo
echo "[8] Slider release → apply"
if grep -q 'button-release-event.*_on_pwm_release' build/rogpower-tray.py && \
   grep -q 'def _on_pwm_release' build/rogpower-tray.py; then
    pass "Slider applies PWM when user releases drag"
else
    fail "Slider lacks release-triggered apply"
fi

echo
echo "[9] Crash protection — try/except on all click handlers"
CRASH_RISK=0
for handler in _toggle_fan_mode _apply_fan_pwm _on_pwm_slider _on_pwm_release _do_open_web_ui _toggle_popup set_profile; do
    if ! awk -v fn="def $handler" '$0 ~ fn {flag=1} flag && /except/ {found=1; exit} flag && /^    def / && !/^    def '$handler'/ {flag=0} END {exit !found}' build/rogpower-tray.py; then
        echo "    missing try/except in $handler"
        CRASH_RISK=$((CRASH_RISK+1))
    fi
done
[ $CRASH_RISK -eq 0 ] && pass "All click handlers wrapped in try/except" || fail "$CRASH_RISK handlers lack crash protection"

echo
echo "[10] C++ binary integrity"
[ -x build/rogpower ] && pass "rogpower binary executable" || fail "rogpower binary missing/not executable"
if build/rogpower ppt show 2>/dev/null | grep -q 'PL1 (SPL):'; then
    pass "rogpower ppt show runs correctly"
else
    fail "rogpower ppt show broken"
fi

echo
echo "[11] Web server end-to-end"
python3 build/rogpower-server.py --port 8878 >/dev/null 2>&1 &
SPID=$!
sleep 2
if curl -s --max-time 2 http://localhost:8878/api/status | python3 -c "import sys,json; d=json.load(sys.stdin); assert 'cpu_temp_c' in d" 2>/dev/null; then
    pass "Web server /api/status returns valid JSON"
else
    fail "Web server /api/status failed"
fi
kill $SPID 2>/dev/null
wait 2>/dev/null

echo
echo "══════════════════════════════"
echo "  $PASS passed, $FAIL failed"
echo "══════════════════════════════"
[ $FAIL -eq 0 ] && exit 0 || exit 1

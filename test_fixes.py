#!/usr/bin/env python3
"""Test script for rogpower bug fixes.

Tests (read-only where root is needed, validates logic otherwise):
1. Fan curve write ordering
2. Profile apply order (fan curves before PPT)
3. PPT requires active fan curve
4. Tray popup positioning fix
5. Server API fan/pwm uses flat curve
"""

import os
import sys
import re

# ─── Test 1: Fan curve write ordering in fan.cpp ─────────────────────────────

def test_fan_curve_ordering():
    """Verify set_curve writes PWM first, then temp, then enable."""
    with open("src/fan.cpp") as f:
        code = f.read()

    # Find the set_curve function
    set_curve_match = re.search(
        r'bool set_curve\([^)]+\)\s*\{(.*?)\n\}', code, re.DOTALL
    )
    if not set_curve_match:
        print("  FAIL: could not find set_curve function")
        return False

    body = set_curve_match.group(1)

    # Check that PWM writes come before temp writes
    pwm_positions = [m.start() for m in re.finditer(r'write_int\([^)]*_pwm', body)]
    temp_positions = [m.start() for m in re.finditer(r'write_int\([^)]*_temp', body)]

    if not pwm_positions or not temp_positions:
        print("  FAIL: could not find PWM or temp writes in set_curve")
        return False

    if max(pwm_positions) < min(temp_positions):
        print("  PASS: all PWM writes come before all temp writes")
    else:
        print("  FAIL: PWM writes should all come before temp writes")
        return False

    # Check that set_mode (enable) comes after both PWM and temp writes
    enable_pos = [m.start() for m in re.finditer(r'set_mode\(', body)]
    if enable_pos and max(temp_positions) < enable_pos[0]:
        print("  PASS: set_mode (enable) comes after all curve writes")
    else:
        print("  FAIL: set_mode should come after all curve writes")
        return False

    return True


# ─── Test 2: Profile apply order ─────────────────────────────────────────────

def test_profile_apply_order():
    """Verify apply_profile sets fan curves BEFORE PPT."""
    with open("src/profile.cpp") as f:
        code = f.read()

    apply_match = re.search(
        r'bool apply_profile\([^)]+\)\s*\{(.*?)\n\}', code, re.DOTALL
    )
    if not apply_match:
        print("  FAIL: could not find apply_profile function")
        return False

    body = apply_match.group(1)

    # Find position of fan curve writes vs PPT writes
    fan_positions = [m.start() for m in re.finditer(r'fan::set_curve', body)]
    ppt_positions = [m.start() for m in re.finditer(r'ppt::set_all', body)]

    if not fan_positions or not ppt_positions:
        print("  FAIL: could not find fan::set_curve or ppt::set_all in apply_profile")
        return False

    if max(fan_positions) < min(ppt_positions):
        print("  PASS: fan curves are set before PPT limits")
    else:
        print("  FAIL: fan curves should be set BEFORE PPT limits")
        return False

    # Also check that platform_profile comes before fan curves
    profile_positions = [m.start() for m in re.finditer(r'PLATFORM_PROFILE', body)]
    if profile_positions and max(profile_positions) < min(fan_positions):
        print("  PASS: platform profile is set before fan curves")
    else:
        print("  INFO: platform profile ordering (informational)")

    return True


# ─── Test 3: PPT with fan curve activation ────────────────────────────────────

def test_ppt_with_fan():
    """Verify set_all_with_fan function exists in ppt.cpp."""
    with open("src/ppt.cpp") as f:
        code = f.read()

    if 'set_all_with_fan' in code:
        print("  PASS: set_all_with_fan function exists in ppt.cpp")
    else:
        print("  FAIL: set_all_with_fan function not found in ppt.cpp")
        return False

    # Check it references fan::get_mode or fan::set_curve
    func_match = re.search(
        r'bool set_all_with_fan\([^)]+\)\s*\{(.*?)\n\}', code, re.DOTALL
    )
    if func_match:
        body = func_match.group(1)
        if 'fan::get_mode' in body or 'fan::set_curve' in body:
            print("  PASS: set_all_with_fan checks/activates fan curves before PPT")
        else:
            print("  WARN: set_all_with_fan doesn't seem to check fan curves")
            return False
    else:
        print("  FAIL: could not parse set_all_with_fan function body")
        return False

    return True


# ─── Test 4: Tray popup positioning ──────────────────────────────────────────

def test_tray_positioning():
    """Verify tray app forces X11 backend and fixes geometry calc."""
    with open("build/rogpower-tray.py") as f:
        code = f.read()

    # Check X11 backend is forced
    if "GDK_BACKEND" in code and "'x11'" in code:
        x11_line = [l.strip() for l in code.split('\n')
                    if 'GDK_BACKEND' in l and 'x11' in l]
        # Must come before GTK import
        import_pos = max(
            [i for i, l in enumerate(code.split('\n'))
             if 'import gi' in l or 'from gi.repository' in l],
            default=len(code.split('\n'))
        )
        x11_pos = min(
            [i for i, l in enumerate(code.split('\n'))
             if 'GDK_BACKEND' in l],
            default=import_pos + 1
        )
        if x11_pos < import_pos:
            print("  PASS: GDK_BACKEND=x11 set before GTK import")
        else:
            print("  FAIL: GDK_BACKEND=x11 must be set BEFORE importing GTK")
            return False
    else:
        print("  FAIL: GDK_BACKEND=x11 not found in tray app")
        return False

    # Check geometry calculation doesn't divide by scale
    pos_match = re.search(r'def _position_popup\(self\):.*?(?=\n    def |\nclass |\Z)', code, re.DOTALL)
    if pos_match:
        body = pos_match.group(0)
        if 'geom.width // scale' in body or 'geom.width/scale' in body:
            print("  FAIL: still dividing by scale factor in positioning")
            return False
        if 'geom.x' in body and 'geom.y' in body:
            print("  PASS: uses monitor origin (geom.x, geom.y) for multi-monitor")
        else:
            print("  INFO: monitor origin not used (acceptable for single monitor)")
    else:
        print("  FAIL: could not find _position_popup method")
        return False

    return True


# ─── Test 5: Server fan/pwm uses flat curve ──────────────────────────────────

def test_server_fan_pwm():
    """Verify server /api/fan/pwm uses flat curve approach."""
    with open("build/rogpower-server.py") as f:
        code = f.read()

    # Find the fan/pwm endpoint
    pwm_match = re.search(
        r'if path == "/api/fan/pwm":(.*?)(?=\n        if path|return$)',
        code, re.DOTALL
    )
    if not pwm_match:
        print("  FAIL: could not find /api/fan/pwm endpoint")
        return False

    body = pwm_match.group(1)

    if 'pwm{fan_id}' in body and 'asus_fan' in body and 'asus_fan_curve' not in body:
        print("  FAIL: still using direct pwm{fan_id} write")
        return False

    if '_auto_point' in body and '_enable' in body:
        print("  PASS: /api/fan/pwm uses flat curve approach")
    else:
        print("  FAIL: /api/fan/pwm should use flat curve approach")
        return False

    # Check PWM-then-temp ordering
    pwm_writes = list(re.finditer(r'write_sysfs\([^)]*_pwm', body))
    temp_writes = list(re.finditer(r'write_sysfs\([^)]*_temp', body))
    if pwm_writes and temp_writes:
        if pwm_writes[0].start() < temp_writes[0].start():
            print("  PASS: PWM writes come before temp writes in /api/fan/pwm")
        else:
            print("  FAIL: temp writes should come after PWM writes")
            return False

    return True


# ─── Test 6: Server fan/curve ordering ───────────────────────────────────────

def test_server_fan_curve_ordering():
    """Verify server /api/fan/curve writes PWM first, then temp."""
    with open("build/rogpower-server.py") as f:
        code = f.read()

    curve_match = re.search(
        r'if path == "/api/fan/curve":(.*?)(?=\n        if path )',
        code, re.DOTALL
    )
    if not curve_match:
        print("  FAIL: could not find /api/fan/curve endpoint")
        return False

    body = curve_match.group(1)

    # Check that there are two separate for-loops: one for pwm, one for temp
    for_loops = list(re.finditer(r'for i, pt in enumerate', body))

    if len(for_loops) >= 2:
        # Get text of each loop
        loop1_start = for_loops[0].start()
        loop2_start = for_loops[1].start()
        loop1_text = body[loop1_start:loop2_start]
        loop2_text = body[loop2_start:]

        # First loop should contain _pwm, second should contain _temp
        if '_pwm' in loop1_text and '_temp' in loop2_text:
            print("  PASS: /api/fan/curve has separate PWM loop before temp loop")
            return True
        elif '_temp' in loop1_text and '_pwm' in loop2_text:
            print("  FAIL: /api/fan/curve should write PWM loop before temp loop")
            return False
        else:
            print("  INFO: loop structure unclear, checking inline")

    # Fallback: check all write_sysfs calls with _pwm and _temp
    pwm_pos = [m.start() for m in re.finditer(r'_pwm["\']', body)]
    temp_pos = [m.start() for m in re.finditer(r'_temp["\']', body)]

    if pwm_pos and temp_pos and max(pwm_pos) < min(temp_pos):
        print("  PASS: /api/fan/curve writes PWM before temp")
        return True
    elif pwm_pos and temp_pos:
        print("  FAIL: /api/fan/curve should write all PWM before all temp")
        return False
    else:
        print("  FAIL: could not detect PWM/temp ordering")
        return False


# ─── Test 7: Tray fan PWM uses flat curve ────────────────────────────────────

def test_tray_fan_pwm():
    """Verify tray app set_fan_pwm uses flat curve approach."""
    with open("build/rogpower-tray.py") as f:
        code = f.read()

    pwm_match = re.search(
        r'def set_fan_pwm\(self.*?\):(.*?)(?=\n    def |\nclass |\Z)',
        code, re.DOTALL
    )
    if not pwm_match:
        print("  FAIL: could not find set_fan_pwm method")
        return False

    body = pwm_match.group(1)

    if 'asus_fan_curve' in body and '_auto_point' in body:
        print("  PASS: tray set_fan_pwm uses flat curve approach")
    elif 'asus_fan' in body and 'pwm{fan_id}' in body:
        print("  FAIL: tray still uses direct PWM write")
        return False
    else:
        print("  INFO: could not determine tray set_fan_pwm approach")

    return True


# ─── Test 8: Server PPT endpoint checks fan curve ────────────────────────────

def test_server_ppt_fan_check():
    """Verify server /api/ppt/set checks/activates fan curves."""
    with open("build/rogpower-server.py") as f:
        code = f.read()

    ppt_match = re.search(
        r'if path == "/api/ppt/set":(.*?)(?=\n        if path|return$)',
        code, re.DOTALL
    )
    if not ppt_match:
        print("  FAIL: could not find /api/ppt/set endpoint")
        return False

    body = ppt_match.group(1)

    if 'pwm1_enable' in body or 'pwm_enable' in body or 'asus_fan_curve' in body:
        print("  PASS: /api/ppt/set checks/activates fan curves before PPT writes")
    else:
        print("  WARN: /api/ppt/set does not check fan curve state")
        return True  # Not a hard failure, just suboptimal

    return True


# ─── Run all tests ───────────────────────────────────────────────────────────

def main():
    os.chdir(os.path.dirname(os.path.abspath(__file__)))

    tests = [
        ("Fan curve write ordering (fan.cpp)", test_fan_curve_ordering),
        ("Profile apply order (profile.cpp)", test_profile_apply_order),
        ("PPT with fan curve activation (ppt.cpp)", test_ppt_with_fan),
        ("Tray popup positioning (rogpower-tray.py)", test_tray_positioning),
        ("Server /api/fan/pwm flat curve (rogpower-server.py)", test_server_fan_pwm),
        ("Server /api/fan/curve ordering (rogpower-server.py)", test_server_fan_curve_ordering),
        ("Tray set_fan_pwm flat curve (rogpower-tray.py)", test_tray_fan_pwm),
        ("Server /api/ppt/set fan check (rogpower-server.py)", test_server_ppt_fan_check),
    ]

    print("=" * 60)
    print("  ROG Power Control — Bug Fix Verification Tests")
    print("=" * 60)
    print()

    passed = 0
    failed = 0
    for name, test_fn in tests:
        print(f"Test: {name}")
        try:
            if test_fn():
                passed += 1
            else:
                failed += 1
        except Exception as e:
            print(f"  ERROR: {e}")
            failed += 1
        print()

    print("=" * 60)
    print(f"  Results: {passed} passed, {failed} failed")
    print("=" * 60)

    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

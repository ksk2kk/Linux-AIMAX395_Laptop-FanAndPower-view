#include "display.hpp"

#if HAS_NCURSES

#include "monitor.hpp"
#include "ppt.hpp"
#include "cpu.hpp"
#include "fan.hpp"
#include "profile.hpp"
#include <ncurses.h>
#include <thread>
#include <chrono>
#include <iomanip>
#include <sstream>

namespace display {

static void draw_box(int y, int x, int h, int w, const char* title) {
    mvhline(y, x, ACS_HLINE, w);
    mvhline(y + h - 1, x, ACS_HLINE, w);
    mvvline(y, x, ACS_VLINE, h);
    mvvline(y, x + w - 1, ACS_VLINE, h);
    mvaddch(y, x, ACS_ULCORNER);
    mvaddch(y, x + w - 1, ACS_URCORNER);
    mvaddch(y + h - 1, x, ACS_LLCORNER);
    mvaddch(y + h - 1, x + w - 1, ACS_LRCORNER);
    if (title) {
        mvprintw(y, x + 2, " %s ", title);
    }
}

static std::string format_power(double w) {
    std::ostringstream ss;
    ss << std::fixed << std::setprecision(1) << w << " W";
    return ss.str();
}

void run_tui(const sysfs::HwmonPaths& paths) {
    initscr();
    cbreak();
    noecho();
    curs_set(0);
    nodelay(stdscr, TRUE);
    keypad(stdscr, TRUE);

    if (has_colors()) {
        start_color();
        init_pair(1, COLOR_GREEN, COLOR_BLACK);
        init_pair(2, COLOR_YELLOW, COLOR_BLACK);
        init_pair(3, COLOR_RED, COLOR_BLACK);
        init_pair(4, COLOR_CYAN, COLOR_BLACK);
        init_pair(5, COLOR_WHITE, COLOR_BLACK);
    }

    Monitor mon(paths);
    // Initial RAPL sample
    mon.sample();
    std::this_thread::sleep_for(std::chrono::milliseconds(200));

    bool running = true;
    while (running) {
        auto data = mon.sample();

        clear();
        int cols = COLS;
        int width = cols > 60 ? 58 : cols - 2;
        int x0 = (cols - width) / 2;

        // Title
        attron(A_BOLD);
        mvprintw(0, x0, "ROG Flow X Power Control - AMD AI Max 395");
        attroff(A_BOLD);

        int y = 2;

        // Power section
        attron(COLOR_PAIR(4) | A_BOLD);
        mvprintw(y, x0, "POWER");
        attroff(COLOR_PAIR(4) | A_BOLD);
        y++;

        mvprintw(y, x0 + 2, "Package (RAPL):  ");
        attron(COLOR_PAIR(data.package_power_w > 60 ? 3 : (data.package_power_w > 30 ? 2 : 1)));
        printw("%s", format_power(data.package_power_w).c_str());
        attroff(COLOR_PAIR(3) | COLOR_PAIR(2) | COLOR_PAIR(1));
        y++;

        mvprintw(y, x0 + 2, "GPU (amdgpu):    ");
        attron(COLOR_PAIR(data.gpu_power_w > 40 ? 3 : (data.gpu_power_w > 15 ? 2 : 1)));
        printw("%s", format_power(data.gpu_power_w).c_str());
        attroff(COLOR_PAIR(3) | COLOR_PAIR(2) | COLOR_PAIR(1));
        y++;

        mvprintw(y, x0 + 2, "Battery:         %s (%s)",
                data.bat_status.c_str(), format_power(data.battery_power_w).c_str());
        y += 2;

        // Temperature section
        attron(COLOR_PAIR(4) | A_BOLD);
        mvprintw(y, x0, "TEMPERATURES");
        attroff(COLOR_PAIR(4) | A_BOLD);
        y++;

        mvprintw(y, x0 + 2, "CPU (Tctl):      ");
        attron(COLOR_PAIR(data.cpu_temp_c > 85 ? 3 : (data.cpu_temp_c > 70 ? 2 : 1)));
        printw("%.1f C", data.cpu_temp_c);
        attroff(COLOR_PAIR(3) | COLOR_PAIR(2) | COLOR_PAIR(1));
        y++;

        mvprintw(y, x0 + 2, "GPU (edge):      ");
        attron(COLOR_PAIR(data.gpu_temp_c > 85 ? 3 : (data.gpu_temp_c > 70 ? 2 : 1)));
        printw("%.1f C", data.gpu_temp_c);
        attroff(COLOR_PAIR(3) | COLOR_PAIR(2) | COLOR_PAIR(1));
        y += 2;

        // Fans section
        attron(COLOR_PAIR(4) | A_BOLD);
        mvprintw(y, x0, "FANS");
        attroff(COLOR_PAIR(4) | A_BOLD);
        y++;

        mvprintw(y, x0 + 2, "CPU Fan:         %d RPM  [%s]",
                data.cpu_fan_rpm, fan::get_mode(1).c_str());
        y++;
        mvprintw(y, x0 + 2, "GPU Fan:         %d RPM  [%s]",
                data.gpu_fan_rpm, fan::get_mode(2).c_str());
        y += 2;

        // CPU section
        attron(COLOR_PAIR(4) | A_BOLD);
        mvprintw(y, x0, "CPU");
        attroff(COLOR_PAIR(4) | A_BOLD);
        y++;

        mvprintw(y, x0 + 2, "Governor:        %s", data.governor.c_str());
        y++;
        mvprintw(y, x0 + 2, "Boost:           %s", data.boost_enabled ? "enabled" : "disabled");
        y++;
        mvprintw(y, x0 + 2, "Avg Frequency:   %d MHz", data.cpu_freq_mhz);
        y += 2;

        // PPT section
        attron(COLOR_PAIR(4) | A_BOLD);
        mvprintw(y, x0, "PPT LIMITS");
        attroff(COLOR_PAIR(4) | A_BOLD);
        y++;

        mvprintw(y, x0 + 2, "PL1 (SPL):       %d W  / %d W max", data.ppt_pl1, PL1_RANGE.max);
        y++;
        mvprintw(y, x0 + 2, "PL2 (SPPT):      %d W  / %d W max", data.ppt_pl2, PL2_RANGE.max);
        y++;
        mvprintw(y, x0 + 2, "PL3 (fPPT):      %d W  / %d W max", data.ppt_pl3, PL3_RANGE.max);
        y += 2;

        // Profile
        mvprintw(y, x0 + 2, "Profile: %s | Battery: %d%%",
                data.platform_profile.c_str(), data.bat_capacity);
        y += 2;

        // Controls
        attron(A_DIM);
        mvprintw(y, x0, "[q]uit  [1]silent [2]balanced [3]performance [4]turbo  [b]oost toggle");
        attroff(A_DIM);

        refresh();

        // Handle input
        int ch = getch();
        switch (ch) {
            case 'q':
            case 'Q':
                running = false;
                break;
            case '1':
                profile::apply_profile(profile::load_profile("silent"));
                break;
            case '2':
                profile::apply_profile(profile::load_profile("balanced"));
                break;
            case '3':
                profile::apply_profile(profile::load_profile("performance"));
                break;
            case '4':
                profile::apply_profile(profile::load_profile("turbo"));
                break;
            case 'b':
            case 'B':
                cpu::set_boost(!data.boost_enabled);
                break;
        }

        std::this_thread::sleep_for(std::chrono::seconds(1));
    }

    endwin();
}

} // namespace display

#else // !HAS_NCURSES

#include <iostream>

namespace display {

void run_tui(const sysfs::HwmonPaths&) {
    std::cerr << "TUI not available: compiled without ncurses support." << std::endl;
    std::cerr << "Install libncurses-dev and rebuild, or use: rogpower monitor --once" << std::endl;
}

} // namespace display

#endif // HAS_NCURSES

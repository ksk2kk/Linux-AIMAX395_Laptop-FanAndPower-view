#include "sysfs.hpp"
#include "monitor.hpp"
#include "ppt.hpp"
#include "cpu.hpp"
#include "fan.hpp"
#include "profile.hpp"
#include "battery.hpp"
#include "daemon.hpp"
#include "display.hpp"
#include <iostream>
#include <string>
#include <vector>
#include <cstring>
#include <filesystem>
#include <unistd.h>
#include <sys/wait.h>
#include <thread>
#include <chrono>

static void print_usage() {
    std::cout << "rogpower - ROG Flow X Power Control (AMD AI Max 395)" << std::endl;
    std::cout << std::endl;
    std::cout << "Usage: rogpower <command> [options]" << std::endl;
    std::cout << std::endl;
    std::cout << "Commands:" << std::endl;
    std::cout << "  monitor [--once|--json]    Live TUI monitor (default), or single snapshot" << std::endl;
    std::cout << "  web [--port N] [--no-open] Start web-based monitoring UI (http://localhost:8080)" << std::endl;
    std::cout << "  ppt show                   Show current PPT power limits" << std::endl;
    std::cout << "  ppt set --pl1 N [--pl2 N] [--pl3 N]  Set PPT limits (watts)" << std::endl;
    std::cout << "  ppt reset                  Reset PPT to defaults (60/75/86 W)" << std::endl;
    std::cout << "  cpu show                   Show CPU status" << std::endl;
    std::cout << "  cpu governor <powersave|performance>" << std::endl;
    std::cout << "  cpu boost <on|off>" << std::endl;
    std::cout << "  fan show                   Show fan status and curves" << std::endl;
    std::cout << "  fan curve --cpu|--gpu \"t:p,t:p,...\"  Set 8-point fan curve" << std::endl;
    std::cout << "  fan mode <auto|custom> [--cpu|--gpu]" << std::endl;
    std::cout << "  profile list               List available profiles" << std::endl;
    std::cout << "  profile apply <name>       Apply a profile" << std::endl;
    std::cout << "  profile save <name>        Save current settings as profile" << std::endl;
    std::cout << "  battery show               Show battery info" << std::endl;
    std::cout << "  battery limit <60-100>     Set charge limit percent" << std::endl;
    std::cout << "  battery mode <0|1|2>       Set charge mode" << std::endl;
    std::cout << "  daemon start               Start PPT reapplication daemon" << std::endl;
    std::cout << "  daemon install             Install systemd service" << std::endl;
    std::cout << "  daemon status              Show daemon status" << std::endl;
    std::cout << std::endl;
    std::cout << "Most commands require root privileges (sudo)." << std::endl;
}

static bool check_root_for_write() {
    if (geteuid() != 0) {
        std::cerr << "Error: this command requires root privileges." << std::endl;
        std::cerr << "Run with: sudo rogpower ..." << std::endl;
        return false;
    }
    return true;
}

int main(int argc, char* argv[]) {
    // Discover hwmon paths
    auto hwmon = sysfs::discover_hwmon();
    if (!hwmon.valid) {
        // Try to proceed with partial info
        if (hwmon.k10temp.empty()) std::cerr << "Warning: k10temp hwmon not found" << std::endl;
        if (hwmon.amdgpu.empty()) std::cerr << "Warning: amdgpu hwmon not found" << std::endl;
        if (hwmon.asus_fan.empty()) std::cerr << "Warning: asus fan hwmon not found" << std::endl;
        if (hwmon.asus_fan_curve.empty()) std::cerr << "Warning: asus_custom_fan_curve hwmon not found" << std::endl;
    }

    fan::init(hwmon.asus_fan, hwmon.asus_fan_curve);

    if (argc < 2) {
        // Default: run TUI monitor
        if (!check_root_for_write()) return 1;
        display::run_tui(hwmon);
        return 0;
    }

    std::string cmd = argv[1];

    if (cmd == "--help" || cmd == "-h" || cmd == "help") {
        print_usage();
        return 0;
    }

    if (cmd == "monitor") {
        std::string mode = (argc > 2) ? argv[2] : "";
        if (mode == "--once") {
            Monitor mon(hwmon);
            mon.print_once();
        } else if (mode == "--json") {
            Monitor mon(hwmon);
            mon.print_json();
        } else {
            if (!check_root_for_write()) return 1;
            display::run_tui(hwmon);
        }
        return 0;
    }

    if (cmd == "web") {
        // Launch Python web UI server
        std::string port = "8080";
        bool open_browser = true;
        for (int i = 2; i < argc; i++) {
            if (std::strcmp(argv[i], "--port") == 0 && i + 1 < argc) {
                port = argv[++i];
            } else if (std::strcmp(argv[i], "--no-open") == 0) {
                open_browser = false;
            }
        }

        // Find the server script
        std::vector<std::string> candidates = {
            "rogpower-server.py",
            "/usr/bin/rogpower-server",
            "/usr/local/bin/rogpower-server",
        };

        // Use the directory of the current executable
        std::string exe_path;
        char buf[4096];
        ssize_t len = readlink("/proc/self/exe", buf, sizeof(buf) - 1);
        if (len != -1) {
            buf[len] = '\0';
            exe_path = std::string(buf);
            auto slash = exe_path.find_last_of('/');
            if (slash != std::string::npos)
                candidates.insert(candidates.begin(), exe_path.substr(0, slash) + "/rogpower-server.py");
        }

        std::string script;
        for (auto& c : candidates) {
            if (std::filesystem::exists(c)) {
                script = c;
                break;
            }
        }

        if (script.empty()) {
            std::cerr << "Error: rogpower-server.py not found. Make sure it's installed alongside rogpower." << std::endl;
            return 1;
        }

        std::cout << "Starting web UI on http://localhost:" << port << std::endl;
        std::cout << "Press Ctrl+C to stop." << std::endl;
        std::cout << std::endl;

        // Launch Python server first (in background)
        std::vector<std::string> args = {"python3", script, "--port", port, "--host", "0.0.0.0"};
        std::vector<const char*> cargs;
        for (auto& a : args) cargs.push_back(a.c_str());
        cargs.push_back(nullptr);

        pid_t server_pid = fork();
        if (server_pid == 0) {
            execvp("python3", const_cast<char* const*>(cargs.data()));
            std::cerr << "Failed to start Python server. Make sure python3 is installed." << std::endl;
            _exit(1);
        } else if (server_pid < 0) {
            std::cerr << "Failed to fork server process" << std::endl;
            return 1;
        }

        // Wait a moment for server to start
        std::this_thread::sleep_for(std::chrono::milliseconds(1500));

        if (open_browser) {
            // Open browser after server is running
            std::string url = "http://localhost:" + port;
            pid_t browser_pid = fork();
            if (browser_pid == 0) {
                // Child: try multiple browsers
                execlp("xdg-open", "xdg-open", url.c_str(), nullptr);
                execlp("open", "open", url.c_str(), nullptr);
                _exit(0);
            }
        }

        // Wait for server to finish
        int status;
        waitpid(server_pid, &status, 0);
        return 0;
    }

    if (cmd == "ppt") {
        if (argc < 3) { std::cerr << "Usage: rogpower ppt <show|set|reset>" << std::endl; return 1; }
        std::string sub = argv[2];

        if (sub == "show") {
            ppt::cmd_show();
        } else if (sub == "set") {
            if (!check_root_for_write()) return 1;
            int pl1 = 0, pl2 = 0, pl3 = 0;
            bool has_pl1 = false, has_pl2 = false, has_pl3 = false;
            for (int i = 3; i < argc - 1; i++) {
                if (std::strcmp(argv[i], "--pl1") == 0) { pl1 = std::stoi(argv[i+1]); has_pl1 = true; i++; }
                else if (std::strcmp(argv[i], "--pl2") == 0) { pl2 = std::stoi(argv[i+1]); has_pl2 = true; i++; }
                else if (std::strcmp(argv[i], "--pl3") == 0) { pl3 = std::stoi(argv[i+1]); has_pl3 = true; i++; }
            }
            if (!has_pl1 && !has_pl2 && !has_pl3) {
                std::cerr << "Usage: rogpower ppt set --pl1 N [--pl2 N] [--pl3 N]" << std::endl;
                return 1;
            }
            ppt::cmd_set(pl1, pl2, pl3, has_pl1, has_pl2, has_pl3);
        } else if (sub == "reset") {
            if (!check_root_for_write()) return 1;
            ppt::cmd_reset();
        } else {
            std::cerr << "Unknown ppt subcommand: " << sub << std::endl;
            return 1;
        }
        return 0;
    }

    if (cmd == "cpu") {
        if (argc < 3) { std::cerr << "Usage: rogpower cpu <show|governor|boost>" << std::endl; return 1; }
        std::string sub = argv[2];

        if (sub == "show") {
            cpu::cmd_show();
        } else if (sub == "governor") {
            if (!check_root_for_write()) return 1;
            if (argc < 4) { std::cerr << "Usage: rogpower cpu governor <powersave|performance>" << std::endl; return 1; }
            cpu::cmd_governor(argv[3]);
        } else if (sub == "boost") {
            if (!check_root_for_write()) return 1;
            if (argc < 4) { std::cerr << "Usage: rogpower cpu boost <on|off>" << std::endl; return 1; }
            cpu::cmd_boost(argv[3]);
        } else {
            std::cerr << "Unknown cpu subcommand: " << sub << std::endl;
            return 1;
        }
        return 0;
    }

    if (cmd == "fan") {
        if (argc < 3) { std::cerr << "Usage: rogpower fan <show|curve|mode>" << std::endl; return 1; }
        std::string sub = argv[2];

        if (sub == "show") {
            fan::cmd_show();
        } else if (sub == "curve") {
            if (!check_root_for_write()) return 1;
            std::string target;
            std::string curve_str;
            for (int i = 3; i < argc; i++) {
                if (std::strcmp(argv[i], "--cpu") == 0 && i + 1 < argc) { target = "cpu"; curve_str = argv[++i]; }
                else if (std::strcmp(argv[i], "--gpu") == 0 && i + 1 < argc) { target = "gpu"; curve_str = argv[++i]; }
            }
            if (target.empty() || curve_str.empty()) {
                std::cerr << "Usage: rogpower fan curve --cpu|--gpu \"t:p,t:p,...\" (8 points)" << std::endl;
                return 1;
            }
            fan::cmd_curve(target, curve_str);
        } else if (sub == "mode") {
            if (!check_root_for_write()) return 1;
            if (argc < 4) { std::cerr << "Usage: rogpower fan mode <auto|custom> [--cpu|--gpu]" << std::endl; return 1; }
            std::string mode = argv[3];
            std::string target = "all";
            for (int i = 4; i < argc; i++) {
                if (std::strcmp(argv[i], "--cpu") == 0) target = "cpu";
                else if (std::strcmp(argv[i], "--gpu") == 0) target = "gpu";
            }
            fan::cmd_mode(mode, target);
        } else {
            std::cerr << "Unknown fan subcommand: " << sub << std::endl;
            return 1;
        }
        return 0;
    }

    if (cmd == "profile") {
        if (argc < 3) { std::cerr << "Usage: rogpower profile <list|apply|save>" << std::endl; return 1; }
        std::string sub = argv[2];

        if (sub == "list") {
            profile::cmd_list();
        } else if (sub == "apply") {
            if (!check_root_for_write()) return 1;
            if (argc < 4) { std::cerr << "Usage: rogpower profile apply <name>" << std::endl; return 1; }
            profile::cmd_apply(argv[3]);
        } else if (sub == "save") {
            if (argc < 4) { std::cerr << "Usage: rogpower profile save <name>" << std::endl; return 1; }
            profile::cmd_save(argv[3]);
        } else {
            std::cerr << "Unknown profile subcommand: " << sub << std::endl;
            return 1;
        }
        return 0;
    }

    if (cmd == "battery") {
        if (argc < 3) { std::cerr << "Usage: rogpower battery <show|limit|mode>" << std::endl; return 1; }
        std::string sub = argv[2];

        if (sub == "show") {
            battery::cmd_show();
        } else if (sub == "limit") {
            if (!check_root_for_write()) return 1;
            if (argc < 4) { std::cerr << "Usage: rogpower battery limit <60-100>" << std::endl; return 1; }
            battery::cmd_limit(std::stoi(argv[3]));
        } else if (sub == "mode") {
            if (!check_root_for_write()) return 1;
            if (argc < 4) { std::cerr << "Usage: rogpower battery mode <0|1|2>" << std::endl; return 1; }
            battery::cmd_mode(std::stoi(argv[3]));
        } else {
            std::cerr << "Unknown battery subcommand: " << sub << std::endl;
            return 1;
        }
        return 0;
    }

    if (cmd == "daemon") {
        if (argc < 3) { std::cerr << "Usage: rogpower daemon <start|install|status>" << std::endl; return 1; }
        std::string sub = argv[2];

        if (sub == "start") {
            if (!check_root_for_write()) return 1;
            ppt_daemon::cmd_start();
        } else if (sub == "install") {
            if (!check_root_for_write()) return 1;
            ppt_daemon::cmd_install();
        } else if (sub == "status") {
            ppt_daemon::cmd_status();
        } else {
            std::cerr << "Unknown daemon subcommand: " << sub << std::endl;
            return 1;
        }
        return 0;
    }

    std::cerr << "Unknown command: " << cmd << std::endl;
    print_usage();
    return 1;
}

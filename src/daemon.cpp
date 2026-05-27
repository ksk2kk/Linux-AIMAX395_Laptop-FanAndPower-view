#include "daemon.hpp"
#include "ppt.hpp"
#include "fan.hpp"
#include "sysfs.hpp"
#include <iostream>
#include <fstream>
#include <thread>
#include <csignal>
#include <filesystem>
#include <chrono>

namespace ppt_daemon {

static volatile bool g_running = true;

static void signal_handler(int) {
    g_running = false;
}

static const std::string CONFIG_PATH = "/etc/rogpower/targets.conf";

struct DaemonConfig {
    int pl1 = 0, pl2 = 0, pl3 = 0;
    bool valid = false;
};

static DaemonConfig load_config() {
    DaemonConfig cfg;
    std::ifstream f(CONFIG_PATH);
    if (!f.is_open()) return cfg;

    std::string line;
    while (std::getline(f, line)) {
        if (line.empty() || line[0] == '#') continue;
        auto eq = line.find('=');
        if (eq == std::string::npos) continue;
        std::string key = line.substr(0, eq);
        std::string val = line.substr(eq + 1);
        if (key == "pl1") cfg.pl1 = std::stoi(val);
        else if (key == "pl2") cfg.pl2 = std::stoi(val);
        else if (key == "pl3") cfg.pl3 = std::stoi(val);
    }
    cfg.valid = (cfg.pl1 > 0 && cfg.pl2 > 0 && cfg.pl3 > 0);
    return cfg;
}

static bool save_config(int pl1, int pl2, int pl3) {
    std::filesystem::create_directories("/etc/rogpower");
    std::ofstream f(CONFIG_PATH);
    if (!f.is_open()) return false;
    f << "# rogpower daemon PPT targets" << std::endl;
    f << "pl1=" << pl1 << std::endl;
    f << "pl2=" << pl2 << std::endl;
    f << "pl3=" << pl3 << std::endl;
    return true;
}

void cmd_start() {
    auto cfg = load_config();
    if (!cfg.valid) {
        auto current = ppt::get_ppt();
        if (current.pl1 == 0) {
            std::cerr << "No PPT targets configured. Set PPT first with: rogpower ppt set --pl1 X --pl2 Y --pl3 Z" << std::endl;
            return;
        }
        save_config(current.pl1, current.pl2, current.pl3);
        cfg.pl1 = current.pl1;
        cfg.pl2 = current.pl2;
        cfg.pl3 = current.pl3;
        cfg.valid = true;
        std::cout << "Using current PPT values as targets: " << cfg.pl1 << "/" << cfg.pl2 << "/" << cfg.pl3 << " W" << std::endl;
    }

    std::signal(SIGTERM, signal_handler);
    std::signal(SIGINT, signal_handler);

    std::cout << "rogpower daemon started (PPT reapplication every 5s)" << std::endl;
    std::cout << "  Targets: PL1=" << cfg.pl1 << "W, PL2=" << cfg.pl2 << "W, PL3=" << cfg.pl3 << "W" << std::endl;
    std::cout << "  Press Ctrl+C to stop" << std::endl;

    auto last_mtime = std::filesystem::last_write_time(CONFIG_PATH);

    while (g_running) {
        // Check if config file changed
        if (std::filesystem::exists(CONFIG_PATH)) {
            auto mtime = std::filesystem::last_write_time(CONFIG_PATH);
            if (mtime != last_mtime) {
                auto new_cfg = load_config();
                if (new_cfg.valid) {
                    cfg = new_cfg;
                    std::cout << "  Config reloaded: " << cfg.pl1 << "/" << cfg.pl2 << "/" << cfg.pl3 << " W" << std::endl;
                }
                last_mtime = mtime;
            }
        }

        // Reapply PPT — the firmware resets these frequently under load changes
        ppt::set_all(cfg.pl1, cfg.pl2, cfg.pl3);

        for (int i = 0; i < 5 && g_running; i++) {
            std::this_thread::sleep_for(std::chrono::seconds(1));
        }
    }
    std::cout << "  Daemon stopped." << std::endl;
}

void cmd_install() {
    std::string exe_path = std::filesystem::canonical("/proc/self/exe").string();
    std::string service = "[Unit]\n"
        "Description=ROG Power Control PPT Reapplication Daemon\n"
        "After=multi-user.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        "ExecStart=" + exe_path + " daemon start\n"
        "Restart=on-failure\n"
        "RestartSec=5\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n";

    std::string service_path = "/etc/systemd/system/rogpower-daemon.service";
    std::ofstream f(service_path);
    if (!f.is_open()) {
        std::cerr << "Failed to write service file (run as root)" << std::endl;
        return;
    }
    f << service;
    f.close();

    std::cout << "Service installed at: " << service_path << std::endl;
    std::cout << "Enable and start with:" << std::endl;
    std::cout << "  sudo systemctl daemon-reload" << std::endl;
    std::cout << "  sudo systemctl enable --now rogpower-daemon" << std::endl;
}

void cmd_status() {
    auto cfg = load_config();
    if (cfg.valid) {
        std::cout << "Daemon config (" << CONFIG_PATH << "):" << std::endl;
        std::cout << "  PL1: " << cfg.pl1 << " W" << std::endl;
        std::cout << "  PL2: " << cfg.pl2 << " W" << std::endl;
        std::cout << "  PL3: " << cfg.pl3 << " W" << std::endl;
    } else {
        std::cout << "No daemon config found at " << CONFIG_PATH << std::endl;
    }

    // Check systemd status
    int ret = std::system("systemctl is-active rogpower-daemon.service >/dev/null 2>&1");
    if (ret == 0) {
        std::cout << "  Service: active (running)" << std::endl;
    } else {
        std::cout << "  Service: inactive" << std::endl;
    }
}

} // namespace ppt_daemon

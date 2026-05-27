# ROG Flow X Power Control - 使用说明

## 已修复的 Bug

### 1. ✅ 风扇转速滑块回弹问题
**问题原因：**
- 滑块每秒从服务器数据被重置，覆盖用户操作
- PWM 直接写入了不存在的 sysfs 路径

**修复方案：**
- 添加 `_fan_slider_user_modified` 标志，防止服务器数据覆盖用户操作
- 风扇 PWM 改为**等比例缩放整个曲线**（8 个点按比例缩放）
- 自动切换到 custom 模式使曲线生效

### 2. ✅ CPU 功耗上限设定无效
**问题原因：**
- 代码仅写入 `firmware-attributes` 路径
- ASUS EC 同时监听 `asus-nb-wmi` 路径，需要双路径写入

**修复方案：**
- C++ 和 Python 端同时写入两个路径：
  - `/sys/devices/virtual/firmware-attributes/asus-armoury/attributes/ppt_pl1_spl/current_value`
  - `/sys/devices/platform/asus-nb-wmi/ppt_pl1_spl`
- 添加读回验证和重试逻辑
- PPT 滑块添加防抖标志

### 3. ✅ UI 窗口显示在桌面左上角
**问题原因：**
- 使用了 `Gtk.WindowType.POPUP`，窗口管理器处理不正确
- 多显示器定位计算未考虑偏移量

**修复方案：**
- 改用 `Gtk.WindowType.TOPLEVEL` + `WindowTypeHint.UTILITY`
- 修复定位公式：`x = geom.x + (geom.width / scale) - popup_w - 20`
- 弹窗出现在**右上角系统托盘图标附近**（贴着任务栏图标）

### 4. ✅ Pango 标记解析错误
**问题原因：**
- GTK 的 `<span>` 标签不支持 CSS `class` 属性

**修复方案：**
- 使用 Pango 兼容的属性：`font_weight="bold" size="x-large"`

---

## 使用方法

### 启动系统托盘应用（推荐）

```bash
# 需要 root 权限
sudo python3 build/rogpower-tray.py
```

**操作方式：**
- **中键点击托盘图标**：显示/隐藏控制面板
- **左/右键点击**：显示快捷菜单
- **控制面板**：包含实时状态、风扇控制、功耗设置、配置文件切换

### 启动 Web UI

```bash
# 需要 root 权限
sudo python3 build/rogpower-server.py

# 然后访问 http://localhost:8080
```

**功能：**
- 实时功耗、温度、风扇监控
- 功耗上限 (PPT) 滑块控制
- 风扇曲线编辑器
- CPU 控制（调度器、超频、EPP）
- 电池管理

### 命令行工具

```bash
# 显示功耗限制
./build/rogpower ppt show

# 设置功耗（需要 sudo）
sudo ./build/rogpower ppt set --pl1 45 --pl2 60 --pl3 70

# 显示风扇状态
./build/rogpower fan show

# 设置风扇模式
sudo ./build/rogpower fan mode custom --cpu

# 应用配置文件
sudo ./build/rogpower profile apply performance

# 实时监控（TUI）
sudo ./build/rogpower monitor
```

---

## 系统要求

### 必需
- Linux 内核 6.x+（支持 `asus-armoury` 驱动）
- Python 3.8+
- GTK 3.0
- AppIndicator3（可选，用于系统托盘）

### 推荐
```bash
# Ubuntu/Debian
sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1

# 如果系统托盘图标不显示（GNOME 用户）
sudo apt install gnome-shell-extension-appindicator
# 然后重启 GNOME Shell (Alt+F2, 输入 'r', 回车)
```

---

## 配置文件

配置文件保存在：`~/.config/rogpower/`

```
~/.config/rogpower/
├── profiles/
│   ├── silent.conf
│   ├── balanced.conf
│   ├── performance.conf
│   └── turbo.conf
└── targets.conf  # 守护进程 PPT 配置
```

---

## 运行测试

```bash
bash build/test_all.sh
```

测试套件包含 30 项自动化测试：
- CLI 命令测试
- API 端点测试
- 滑块防弹修复验证
- 风扇曲线缩放测试
- 语法检查

---

## 技术细节

### 风扇控制原理

ASUS WMI 驱动不暴露直接的 `pwm1` 文件，只提供 8 点曲线接口：
- `/sys/class/hwmon/hwmon*/pwm1_auto_point{1-8}_temp`
- `/sys/class/hwmon/hwmon*/pwm1_auto_point{1-8}_pwm`

**实现方案：** 等比例缩放曲线
- 读取当前 8 个点的 PWM 值
- 计算缩放比例：`scale = target_pwm / max_pwm`
- 对所有点应用缩放：`new_pwm = old_pwm * scale`
- 切换到 custom 模式（`pwm1_enable = 1`）

### PPT 双路径写入

ASUS EC 同时监听两个路径：
1. `firmware-attributes` 接口（标准）
2. `asus-nb-wmi` 直接属性（兼容性）

代码同时写入两个路径确保 EC 接受设置。

---

## 故障排除

### 系统托盘图标不显示
```bash
# 安装 GNOME 扩展
sudo apt install gnome-shell-extension-appindicator

# 重启 GNOME Shell
# Alt+F2, 输入 'r', 回车
```

### 无法写入 sysfs
确保以 root 运行：
```bash
sudo python3 build/rogpower-tray.py
sudo python3 build/rogpower-server.py
```

### dbus-launch 错误
安装 dbus-x11：
```bash
sudo apt install dbus-x11
```

---

## 修改的文件

| 文件 | 改动说明 |
|------|---------|
| `src/fan.cpp/hpp` | 新增 `set_pwm()` 曲线缩放函数 |
| `src/ppt.cpp` | PPT 双路径写入 |
| `src/sysfs.hpp` | 添加 asus-nb-wmi PPT 路径常量 |
| `build/rogpower` | 重新编译的二进制 |
| `build/rogpower-server.py` | PPT 双路径 + 曲线缩放风扇 PWM |
| `build/rogpower-tray.py` | TOPLEVEL 窗口 + 滑块防弹 + 定位修复 |
| `build/rogpower-ui.html` | 滑块防弹标志 |
| `build/test_all.sh` | 30 项自动化测试 |

---

## 许可证

本项目用于 ASUS ROG Flow X 笔记本电脑的功耗和风扇控制。

## 致谢

- Linux 内核 `asus-armoury` 驱动开发者
- ASUS ROG Linux 社区
- ghelper 项目（Rust 实现的参考）

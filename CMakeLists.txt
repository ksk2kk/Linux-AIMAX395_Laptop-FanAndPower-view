cmake_minimum_required(VERSION 3.20)
project(rogpower VERSION 1.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

find_package(Curses)

add_executable(rogpower
    src/main.cpp
    src/sysfs.cpp
    src/monitor.cpp
    src/ppt.cpp
    src/cpu.cpp
    src/fan.cpp
    src/profile.cpp
    src/battery.cpp
    src/daemon.cpp
    src/display.cpp
)

if(CURSES_FOUND)
    target_include_directories(rogpower PRIVATE ${CURSES_INCLUDE_DIRS})
    target_link_libraries(rogpower PRIVATE ${CURSES_LIBRARIES})
    target_compile_definitions(rogpower PRIVATE HAS_NCURSES=1)
else()
    message(WARNING "ncurses not found - TUI disabled. Install libncurses-dev for full functionality.")
    target_compile_definitions(rogpower PRIVATE HAS_NCURSES=0)
endif()

install(TARGETS rogpower DESTINATION bin)
install(FILES build/rogpower-server.py DESTINATION bin RENAME rogpower-server PERMISSIONS OWNER_READ OWNER_WRITE OWNER_EXECUTE GROUP_READ GROUP_EXECUTE WORLD_READ WORLD_EXECUTE)
install(FILES build/rogpower-ui.html DESTINATION share/rogpower RENAME index.html)

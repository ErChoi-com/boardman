# Builds rp2040_board.c on the Pico SDK that PICO_SDK_PATH names. The test copies both files into a folder,
# this one as CMakeLists.txt.
cmake_minimum_required(VERSION 3.13)
include($ENV{PICO_SDK_PATH}/pico_sdk_init.cmake)
project(rp2040_board C CXX ASM)
pico_sdk_init()
add_executable(board rp2040_board.c)
target_link_libraries(board pico_stdlib hardware_pwm hardware_adc hardware_watchdog hardware_i2c hardware_pio hardware_flash)
pico_enable_stdio_uart(board 1)
pico_enable_stdio_usb(board 0)

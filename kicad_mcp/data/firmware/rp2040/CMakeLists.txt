# {name}: firmware for an RP2040 on the Pico SDK. Needs CMake, Ninja, arm-none-eabi-gcc and PICO_SDK_PATH.
cmake_minimum_required(VERSION 3.13)
if(NOT PICO_SDK_PATH)
    set(PICO_SDK_PATH $ENV{{PICO_SDK_PATH}})
endif()
if(NOT EXISTS "${{PICO_SDK_PATH}}/pico_sdk_init.cmake")
    message(FATAL_ERROR "PICO_SDK_PATH does not name the Pico SDK")
endif()
set(PICO_BOARD {board})
set(PICO_FLASH_SIZE_BYTES {flash})     # {flash_from}
include("${{PICO_SDK_PATH}}/pico_sdk_init.cmake")
project({name} C CXX ASM)
pico_sdk_init()

file(GLOB SOURCES CONFIGURE_DEPENDS src/*.c src/*.cpp src/*.S)
add_executable({name} ${{SOURCES}})
target_compile_options({name} PRIVATE -Wall)
target_link_libraries({name} pico_stdlib hardware_adc hardware_i2c hardware_pwm hardware_spi hardware_uart)
# For a .uf2 to drop on the board's USB drive, take the # off the next line. The first time, the SDK downloads and
# builds its picotool for that.
# pico_add_extra_outputs({name})

# SPDX-License-Identifier: Apache-2.0
cmake_minimum_required(VERSION 3.20.0)

# The pins come from the board's own list, at every build.
set(PINS ${CMAKE_CURRENT_SOURCE_DIR}/../design/pins.py)
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS ${PINS} pins_to_overlay.py)
find_package(Python3 REQUIRED COMPONENTS Interpreter)
execute_process(COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/pins_to_overlay.py ${PINS}
                OUTPUT_FILE ${CMAKE_BINARY_DIR}/pins.overlay RESULT_VARIABLE bad)
if(bad)
  message(FATAL_ERROR "the pins don't fit, see above")
endif()
list(APPEND EXTRA_DTC_OVERLAY_FILE ${CMAKE_BINARY_DIR}/pins.overlay)

list(APPEND BOARD_ROOT ${CMAKE_CURRENT_SOURCE_DIR})
if(NOT DEFINED BOARD)
  set(BOARD pocket_pad)
endif()
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(pocket_pad C)
target_sources(app PRIVATE src/main.c src/logic.c src/report.c src/analog.c src/power.c src/ble.c src/usb.c)
target_include_directories(app PRIVATE ${ZEPHYR_BASE}/subsys/bluetooth) # host/keys.h, for ble.c

# SPDX-License-Identifier: Apache-2.0
# The gamepad's own main.c, ble.c, logic.c and report.c, for BabbleSim's simulated chip. -DPROGRAM=folder tries other sources than ../../../src.
cmake_minimum_required(VERSION 3.20.0)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(pad_in_the_air C)
if(NOT DEFINED PROGRAM)
  set(PROGRAM ${CMAKE_CURRENT_SOURCE_DIR}/../../../src)
endif()
target_sources(app PRIVATE ${PROGRAM}/main.c ${PROGRAM}/ble.c ${PROGRAM}/logic.c ${PROGRAM}/report.c stand_in.c)
target_include_directories(app PRIVATE ${PROGRAM} .. ${ZEPHYR_BASE}/subsys/bluetooth)
zephyr_include_directories(${BSIM_COMPONENTS_PATH}/libUtilv1/src/ ${BSIM_COMPONENTS_PATH}/libPhyComv1/src/)

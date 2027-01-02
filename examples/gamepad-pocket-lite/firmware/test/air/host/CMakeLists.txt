# SPDX-License-Identifier: Apache-2.0
cmake_minimum_required(VERSION 3.20.0)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(host_in_the_air C)
target_sources(app PRIVATE host.c)
target_include_directories(app PRIVATE ..)
zephyr_include_directories(${BSIM_COMPONENTS_PATH}/libUtilv1/src/ ${BSIM_COMPONENTS_PATH}/libPhyComv1/src/)
if(OLD) # a phone or computer from before Bluetooth 4.2, which pairs the old way
  file(WRITE ${CMAKE_BINARY_DIR}/old.h "#undef CONFIG_BT_ECC\n")
  set_property(SOURCE ${ZEPHYR_BASE}/subsys/bluetooth/host/smp.c TARGET_DIRECTORY subsys__bluetooth__host APPEND_STRING PROPERTY COMPILE_FLAGS " -include ${CMAKE_BINARY_DIR}/old.h")
endif()

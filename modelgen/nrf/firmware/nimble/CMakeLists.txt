# SPDX-License-Identifier: Apache-2.0
#
# Bluetooth LE on the nRF52840 with Apache NimBLE, host and link layer.
#
#   python fetch.py
#   cmake -B build -G Ninja
#   cmake --build build
#
# gives build/<program>.elf and .hex. The same on Windows and Linux.
cmake_minimum_required(VERSION 3.16)
if(NOT CMAKE_TOOLCHAIN_FILE)
  set(CMAKE_TOOLCHAIN_FILE "${CMAKE_CURRENT_LIST_DIR}/cmake/arm-none-eabi.cmake")
endif()
project(nimble-nrf52840 C)

set(TP "${CMAKE_CURRENT_LIST_DIR}/third_party")
if(NOT EXISTS "${TP}/mynewt-nimble/LICENSE")
  message(FATAL_ERROR "third_party/ is empty: run  python fetch.py  first")
endif()

# --- compiler ----------------------------------------------------------------
# No folder names of this computer in the output: the ELF is the same anywhere.
set(CPU -mcpu=cortex-m4 -mthumb -mfloat-abi=hard -mfpu=fpv4-sp-d16)
add_compile_options(${CPU} -std=gnu11 -O2 -g -ffunction-sections -fdata-sections
                    -fno-common "-ffile-prefix-map=${CMAKE_BINARY_DIR}=build"
                    "-ffile-prefix-map=${CMAKE_CURRENT_LIST_DIR}/=")
add_compile_definitions(NRF52840_XXAA)

# --- NimBLE and its company ----------------------------------------------------
set(N "${TP}/mynewt-nimble")
set(R "${TP}/FreeRTOS-Kernel")
set(X "${TP}/nrfx")
set(M "${TP}/mbedtls")

file(GLOB NIMBLE_SRC CONFIGURE_DEPENDS
  ${N}/nimble/host/src/*.c
  ${N}/nimble/host/util/src/*.c
  ${N}/nimble/host/services/gap/src/*.c
  ${N}/nimble/host/services/gatt/src/*.c
  ${N}/nimble/host/services/bas/src/*.c
  ${N}/nimble/transport/src/*.c
  ${N}/nimble/controller/src/*.c
  ${N}/nimble/drivers/nrf5x/src/*.c
  ${N}/porting/nimble/src/*.c)
list(APPEND NIMBLE_SRC
  ${N}/nimble/host/store/config/src/ble_store_config.c
  ${N}/nimble/drivers/nrf5x/src/nrf52/phy.c
  ${N}/porting/npl/freertos/src/npl_os_freertos.c)

set(RTOS_SRC ${R}/tasks.c ${R}/queue.c ${R}/list.c ${R}/timers.c
  ${R}/portable/GCC/ARM_CM4F/port.c ${R}/portable/MemMang/heap_3.c)
set_source_files_properties(${R}/portable/GCC/ARM_CM4F/port.c PROPERTIES
  COMPILE_DEFINITIONS PORT_C_WITHOUT_ASSERT)        # why: port/FreeRTOSConfig.h

set(CRYPTO_SRC)
foreach(f aes bignum bignum_core bignum_mod bignum_mod_raw cipher cipher_wrap cmac
          constant_time ecdh ecp ecp_curves platform_util)
  list(APPEND CRYPTO_SRC ${M}/library/${f}.c)
endforeach()

set(START_SRC ${X}/bsp/stable/mdk/common/startup_nrf_common.c
  ${X}/bsp/stable/mdk/nrf52/system_nrf52.c)
set_source_files_properties(${X}/bsp/stable/mdk/common/startup_nrf_common.c PROPERTIES
  COMPILE_DEFINITIONS "__START=app_start;__STACK_SIZE=2048;__HEAP_SIZE=32768"
  COMPILE_OPTIONS -Wno-attributes)

set(PORT_SRC port/main.c port/board.c port/console.c port/bond_store.c)
set_source_files_properties(${PORT_SRC} PROPERTIES COMPILE_OPTIONS "-Wall;-Wextra")

set(INCLUDES
  ${N}/nimble/include ${N}/nimble/host/include ${N}/nimble/host/util/include
  ${N}/nimble/host/services/gap/include ${N}/nimble/host/services/gatt/include
  ${N}/nimble/host/services/bas/include
  ${N}/nimble/host/store/config/include ${N}/nimble/host/store/config/src
  ${N}/nimble/transport/include ${N}/nimble/controller/include
  ${N}/nimble/drivers/nrf5x/include
  ${N}/porting/nimble/include ${N}/porting/npl/freertos/include
  ${R}/include ${R}/portable/GCC/ARM_CM4F
  ${X} ${X}/hal ${X}/templates ${X}/bsp/stable ${X}/bsp/stable/mdk ${X}/bsp/stable/mdk/common
  ${X}/bsp/stable/mdk/nrf52 ${X}/bsp/stable/mdk/nrf52/nrf52840
  ${X}/bsp/stable/soc ${X}/bsp/stable/templates
  ${TP}/CMSIS_6/CMSIS/Core/Include ${M}/include)

# --- programs ------------------------------------------------------------------
# program(<name> <source> CENTRAL|PERIPHERAL [BONDING] [FAST] [OPEN] [TARGET_NAME <name>])
# NimBLE's settings differ per program, so each one compiles the stack for itself.
function(program name source role)
  cmake_parse_arguments(P "BONDING;FAST;OPEN" "TARGET_NAME" "" ${ARGN})
  add_executable(${name} ${source} ${PORT_SRC} ${NIMBLE_SRC} ${RTOS_SRC} ${CRYPTO_SRC}
                 ${START_SRC})
  set_source_files_properties(${source} PROPERTIES COMPILE_OPTIONS "-Wall;-Wextra")
  # port/ comes first: some of its headers take the place of NimBLE's.
  target_include_directories(${name} BEFORE PRIVATE port)
  target_include_directories(${name} SYSTEM PRIVATE ${INCLUDES})
  target_compile_definitions(${name} PRIVATE
    APP_NAME="${name}" APP_${role}=1
    APP_BONDING=$<BOOL:${P_BONDING}> APP_FAST=$<BOOL:${P_FAST}>
    APP_OPEN=$<BOOL:${P_OPEN}>
    NIMBLE_CFG_CONTROLLER=1
    FREERTOS                                    # radio interrupt at priority 5, not 0
    NIMBLE_NPL_OS_EXTRA_INCLUDE="nrf.h"
    MBEDTLS_CONFIG_FILE="app_mbedtls_config.h")
  if(P_TARGET_NAME)
    target_compile_definitions(${name} PRIVATE TARGET_NAME="${P_TARGET_NAME}")
  endif()
  target_link_options(${name} PRIVATE ${CPU} -nostartfiles --specs=nano.specs
    -T "${CMAKE_CURRENT_LIST_DIR}/nrf52840.ld" -L "${X}/bsp/stable/mdk/common"
    -Wl,--gc-sections -Wl,-Map=${name}.map -Wl,--no-warn-rwx-segments)
  set_target_properties(${name} PROPERTIES
    LINK_DEPENDS "${CMAKE_CURRENT_LIST_DIR}/nrf52840.ld")
  add_custom_command(TARGET ${name} POST_BUILD
    COMMAND "${ARM_OBJCOPY}" -O ihex $<TARGET_FILE:${name}> ${name}.hex
    COMMAND "${ARM_SIZE}" $<TARGET_FILE:${name}>
    VERBATIM)
endfunction()

program(peripheral          src/peripheral.c PERIPHERAL)
program(peripheral_2m_dle   src/peripheral.c PERIPHERAL FAST)
program(gamepad             src/gamepad.c    PERIPHERAL BONDING)
program(gamepad_2m_dle      src/gamepad.c    PERIPHERAL BONDING FAST)
program(central             src/central.c    CENTRAL BONDING TARGET_NAME "NimBLE Gamepad")
program(central_2m_dle      src/central.c    CENTRAL BONDING FAST TARGET_NAME "NimBLE Gamepad")
program(central_counter     src/central.c    CENTRAL BONDING TARGET_NAME "NimBLE Counter")
program(central_counter_open src/central.c   CENTRAL BONDING OPEN TARGET_NAME "NimBLE Counter")
program(central_counter_2m_dle src/central.c CENTRAL BONDING FAST TARGET_NAME "NimBLE Counter")

# SPDX-License-Identifier: Apache-2.0
# The Arm GNU toolchain, from the PATH or from -DARM_GCC_BIN=<its bin folder>.
set(CMAKE_SYSTEM_NAME Generic)
set(CMAKE_SYSTEM_PROCESSOR cortex-m4)
set(CMAKE_TRY_COMPILE_TARGET_TYPE STATIC_LIBRARY)
set(CMAKE_TRY_COMPILE_PLATFORM_VARIABLES ARM_GCC_BIN)

set(ARM_GCC_BIN "" CACHE PATH "Folder of arm-none-eabi-gcc, if it is not on the PATH")
find_program(ARM_GCC arm-none-eabi-gcc HINTS "${ARM_GCC_BIN}" REQUIRED)
find_program(ARM_OBJCOPY arm-none-eabi-objcopy HINTS "${ARM_GCC_BIN}" REQUIRED)
find_program(ARM_SIZE arm-none-eabi-size HINTS "${ARM_GCC_BIN}" REQUIRED)
set(CMAKE_C_COMPILER "${ARM_GCC}")
set(CMAKE_EXECUTABLE_SUFFIX_C ".elf")

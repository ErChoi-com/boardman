# SPDX-License-Identifier: Apache-2.0
# The cable side (src/usb.c) as a program for a Linux computer, with Zephyr's pretended USB plug, offered over USB/IP.
cmake_minimum_required(VERSION 3.20.0)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(pocket_pad_usb_test C)
target_sources(app PRIVATE main.c ../../src/usb.c ../../src/report.c)

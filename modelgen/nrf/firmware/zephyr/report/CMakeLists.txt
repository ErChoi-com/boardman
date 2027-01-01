# SPDX-License-Identifier: Apache-2.0
if(CONFIG_BLE_REPORT)
  zephyr_library()
  zephyr_library_sources(report.c)
endif()

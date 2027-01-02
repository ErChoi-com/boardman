# Third-party notices

Parts of this project are adapted from the projects below, used under the MIT License.

## mixelpixx/KiCAD-MCP-Server
https://github.com/mixelpixx/KiCAD-MCP-Server

Used in `kicad_mcp/pcb/rules.py` (net-class pattern escaping) and `kicad_mcp/pcb/specctra.py` (SES placement
stripping, track locking around SES import).
Also informed the subprocess zone fill in `kicad_mcp/pcb/routing.py`, the hierarchical-sheet tools in
`kicad_mcp/sch/hierarchy.py`, and the tool list of `kicad_mcp/pcb/pcb_extra.py` (keep-outs, stitching vias,
point/region queries, footprint arrays and replacement, stackup), `kicad_mcp/sch/schematic_extra.py` and
`kicad_mcp/lib/custom_parts.py`; that code is written fresh here.
`kicad_mcp/_mixelpixx/svg_import.py` is its `python/commands/svg_import.py`, copied unchanged; its SVG parser
feeds `import_svg_logo` in `kicad_mcp/pcb/board_shapes.py`, whose outline shapes and graphics edit follow its
`board/outline.py`. The unit-aware pin lookup in `kicad_mcp/sch/sch_units_buses.py` follows its `pin_locator.py`.
Its tool list also informed `board_shapes.py`, `pcb_vias_arcs.py`, `sch_graphics_variants.py` and
`pcb_models_stackup.py` (written fresh).

```
MIT License

Copyright (c) 2024 mixelpixx

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## claynicholson/copper-kicad-mcp
https://github.com/claynicholson/copper-kicad-mcp

Used in `kicad_mcp/design/batch.py` (the `sch_apply` batch-of-ops design with a check after each op
and example-shaped error hints).
`kicad_mcp/pcb/placer.py` and `kicad_mcp/pcb/part.py` come from copper's `pcb/place.py` (automatic placement: roles, power stages,
the greedy placer) and have been changed and added to since; the files beside them that the placer uses (`place_anneal.py`,
`settle.py`, `decaps.py`, `bounds.py`, `spacing.py` and the like) are boardman's own.
`kicad_mcp/pcb/layout.py` builds the snapshot it reads in the same shape as copper's board worker.
`kicad_mcp/_copper/pcb/guided`, `_copper/pcb/v2` and `_copper/pcb/workers/{guided_board,_kiguard}.py` are
copper's built-in autorouter, since reworked (its search now in `_copper/pcb/core`, its file access in `boardfile.py`); the other files in `kicad_mcp/_copper` are shims written
for this project. The antenna-region and "PCB Edge" detection in `layout.py` follow copper's
`pcb/workers/board.py`. `kicad_mcp/data/jlc_rotations.json` is copper's JLCPCB rotation table, with some
rows changed and added here, and `kicad_mcp/output/fab.py` follows copper's fab-package flow (gate, BOM/CPL columns, corrections).
`kicad_mcp/pcb/highspeed.py` measures pairs with the vendored router's `coupled_stats` and `dp_complement`;
differential-pair coupling and length tuning are that router's.

```
MIT License

Copyright (c) 2026 Clay Nicholson

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## ErChoi-com/DiscordBot and ErChoi-com/agent-harness
https://github.com/ErChoi-com/DiscordBot (MIT License, Copyright (c) 2026 ErChoi-com)
https://github.com/ErChoi-com/agent-harness (by the same author; no license file in it as of 20a1fcc)

The test templates began in DiscordBot (`scripts/quality/`) and were audited and extended in agent-harness
(`templates/python/quality/`, taken at 20a1fcc). `tests/quality/structures.py`, `failures.py` and `threads.py` are
agent-harness's, copied unchanged. `kicad_mcp/generated_tests/properties.py` is its `properties.py` with DiscordBot's
`deterministic` and boardman's own additions kept: `catches`, `shrink` (and `stateful` shrinking what it reports),
the reversed order in `order_independent`, and `monotonic`'s tolerance and item-by-item comparison.
`tests/test_quality_properties.py` and `tests/test_quality_structures.py` are DiscordBot's tests of the two,
adapted to run without pytest and extended; `tests/test_quality_failures.py` and `tests/test_quality_threads.py`
are written here, with planted mistakes after agent-harness's `templates/c/test_templates.c`. `tests/conftest.py` (autouse isolation fixtures), `tests/run_tests.py` (ResourceWarning
as an error, after its pytest.ini) and the seeded "every tool, hostile arguments, must never
crash" test (`tests/tools_never_crash_test.py`) follow its test suite.

## STMicroelectronics SVDs (modm-io/cmsis-svd-stm32)
https://github.com/modm-io/cmsis-svd-stm32 (Apache License 2.0, Copyright (c) 2025 STMicroelectronics)

`tests/data/modelgen_adc/svd/cmsis-svd-stm32/stm32c0/STM32C011.svd` and `.../stm32g4/STM32G431.svd` are ST's SVDs
from commit e79021a, cut to the ADC block the recipe tests read (modelgen/adc/make_test_svds.py); each keeps
its licence header unchanged.

## Nordic Semiconductor register data (nrfx)
https://github.com/NordicSemiconductor/nrfx (BSD 3-Clause License), commit 5822caf

`kicad_mcp/data/renode/chips/nrf52840.json`, `nrf52833.json`, `nrf54l15.json` and the files in the folders of the same names hold the register names, offsets, fields and reset values of Nordic's SVD files
(`bsp/stable/mdk`), taken out by `modelgen/nrf/build.py`.

```
Copyright (c) 2017 - 2026, Nordic Semiconductor ASA
All rights reserved.

SPDX-License-Identifier: BSD-3-Clause

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice, this
   list of conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright
   notice, this list of conditions and the following disclaimer in the
   documentation and/or other materials provided with the distribution.

3. Neither the name of the copyright holder nor the names of its
   contributors may be used to endorse or promote products derived from this
   software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE
LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
POSSIBILITY OF SUCH DAMAGE.
```

## Zephyr
https://github.com/zephyrproject-rtos/zephyr (Apache License 2.0), v4.5.1, commit 4e66dbff

`kicad_mcp/data/peers/ble_hid_host.elf`, `tests/data/bluetooth/pad_nrf52840.elf` and `pad_nrf54l15.elf` are boardman's own programs (source in
`modelgen/nrf/firmware/zephyr`, built by `build.sh` there), and `tests/data/bluetooth/usb_mouse_nrf52840.elf` is Zephyr's sample `subsys/usb/hid-mouse`, each built with Zephyr
and these modules of its west.yml: hal_nordic (BSD 3-Clause, Nordic Semiconductor, as above), CMSIS 6 (Apache-2.0, Arm), Mbed TLS and TF-PSA-Crypto (Apache-2.0 or
GPL-2.0-or-later, used under Apache-2.0), and the C library of Debian's arm-none-eabi toolchain (newlib, BSD-style licences). The Apache License 2.0:
`kicad_mcp/data/peers/LICENSE-Apache-2.0.txt`

# Used by tests, not included

## libopencm3
https://github.com/libopencm3/libopencm3 (LGPL-3.0-or-later)

`tests/firmware/usb_cdc_echo.c` is written for its USB stack, and `tests/test_usb.py` links the two when
`LIBOPENCM3` names a built checkout. No libopencm3 code is in this repository.

## Arduino AVR core
https://github.com/arduino/ArduinoCore-avr (LGPL-2.1-or-later)

`tests/test_fwsim_avr.py` builds `tests/firmware/arduino_uno.cpp` with the core installed on the machine
(Debian's `arduino-core-avr`, or `ARDUINO_AVR`). None of its code is in this repository.

## Raspberry Pi Pico SDK and pico-examples
https://github.com/raspberrypi/pico-sdk and https://github.com/raspberrypi/pico-examples (BSD 3-Clause License,
Copyright (c) 2020 Raspberry Pi (Trading) Ltd.)

`tests/test_fwsim_rp2040.py` builds its RP2040 test programs with an unmodified checkout, when one is given.

## TinyUSB
https://github.com/hathach/tinyusb (MIT License, Copyright (c) 2012-2026 Ha Thach)

`tests/test_usbip.py` builds two of its examples, unmodified, from a checkout of commit 7b6a802, when one is given.

# Fetched at setup, not included

## STMicroelectronics SVDs (cmsis-svd/cmsis-svd-data)
https://github.com/cmsis-svd/cmsis-svd-data (STMicro files: ST's End User License Agreement, data/STMicro/License.html)

`tests/fetch_modelgen_svds.py` downloads the STM32F103xx, F407, L0x3 and L15xC SVDs from commit c65f855, checks
each one's SHA-256 (tests/data/modelgen_adc/svd/fetch.json) and puts them beside the cut ones, for the ADC recipe
tests. They are not in this repository.

## Reference manuals
No text of ST's or Puya's reference manuals is in this repository. `tests/data/modelgen_adc/manuals` holds
stand-ins written by modelgen/adc/make_test_manuals.py: section and figure numbers with placeholder titles, page
markers, and the register and field names a cited page prints. Elsewhere, sources cite document, page and value,
with at most a short quote.

## avr8js
https://github.com/wokwi/avr8js (MIT License, Copyright (c) 2019-2025 Uri Shaked)

`python -m kicad_mcp.fwsim` downloads the npm package `avr8js` 0.21.1, checks its SHA-512 and unpacks it with its
licence into `~/.boardman/tools` (or `BOARDMAN_TOOLS`). `kicad_mcp/data/fwsim/avr.mjs` runs AVR firmware on it.

## rp2040js
https://github.com/wokwi/rp2040js (MIT License, Copyright (c) 2021 Uri Shaked)

The same command downloads the npm package `rp2040js` 1.4.4, checks its SHA-512 and unpacks it with its licence.
`kicad_mcp/data/fwsim/rp2040.mjs` runs RP2040 firmware on it.

The RP2040's own boot ROM is neither included, downloaded nor run: part of it (the mufplib floating-point code) is
licensed for use on an RP2040 device only. `kicad_mcp/data/fwsim/rp2040_rom.mjs` is boardman's own stand-in, written
from the function list in the Pico SDK's headers.

## STMicroelectronics/STM32_open_pin_data
https://github.com/STMicroelectronics/STM32_open_pin_data (release STM32CubeMX-DB.6.0.190, BSD 3-Clause)

`kicad_mcp/data/firmware/stm32.json` holds facts taken from it by `modelgen/gen/fwdata.py`: which pin carries which serial signal, and
flash and RAM sizes. The same file holds the hashes of files in STMicroelectronics' `cmsis_core` and `cmsis_device_*` repositories
(Apache License 2.0). Those files are not in this repository: `create(firmware=...)` fetches the ones a chip needs from ST's GitHub into
the user's project, with their licences beside them.

```
BSD 3-Clause License

Copyright (c) 2020, STMicroelectronics
All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice, this
   list of conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.

3. Neither the name of the copyright holder nor the names of its
   contributors may be used to endorse or promote products derived from
   this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```

## Raspberry Pi pico-examples
https://github.com/raspberrypi/pico-examples

`tests/firmware/pico-examples/uart_tx.c` and `uart_tx.pio` are its `pio/uart_tx`, at `sdk-2.1.1`, unchanged. Only a test uses them.

```
Copyright 2020 (c) 2020 Raspberry Pi (Trading) Ltd.

Redistribution and use in source and binary forms, with or without modification, are permitted provided that the
following conditions are met:

1. Redistributions of source code must retain the above copyright notice, this list of conditions and the following
   disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice, this list of conditions and the following
   disclaimer in the documentation and/or other materials provided with the distribution.

3. Neither the name of the copyright holder nor the names of its contributors may be used to endorse or promote products
   derived from this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES,
INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY,
WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF
THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```

# Run as a program, not included

## Verilator
https://github.com/verilator/verilator (LGPL-3.0-only or Artistic-2.0, Copyright (c) 2003-2024 Wilson Snyder)

`kicad_mcp/silicon/build.py` runs the Verilator installed on the machine and compiles its runtime (`verilated.cpp` and others, under
the same licences) into the library it makes of a user's own chip, on that machine. None of its code is in this repository. The
chips in `examples/chips/` are boardman's own.

## LibreLane and the programs it runs
https://github.com/librelane/librelane (Apache-2.0), with Yosys (ISC), OpenROAD (GPL-3.0-or-later in LibreLane's Python packages),
Magic (MIT-style), Netgen (GPL-1.0) and KLayout (GPL-3.0-or-later)

`kicad_mcp/silicon/layout.py` starts the LibreLane installed on the machine as a program of its own. None of their code is in this
repository.

## Yosys, nextpnr, Project IceStorm and Project Trellis
https://github.com/YosysHQ/yosys, https://github.com/YosysHQ/nextpnr, https://github.com/YosysHQ/icestorm,
https://github.com/YosysHQ/prjtrellis (all ISC)

`kicad_mcp/silicon/fpga.py` starts the ones installed on the machine as programs of their own. None of their code is in this repository:
the models of the FPGAs' cells, `kicad_mcp/data/silicon/ice40_ram.v` and `ecp5_cells.v`, and the tables of pins are boardman's own.

## GF180MCU open chip kit
https://github.com/google/gf180mcu-pdk (Apache-2.0, Copyright GlobalFoundries PDK Authors)

LibreLane's downloader fetches it. A layout made with it contains the kit's cells, and so does its GDS file. The same holds for the
SkyWater 130 kit (https://github.com/google/skywater-pdk, Apache-2.0) when a chip is laid out in it.

## The chip makers' open files
Downloaded at the commit that `kicad_mcp/silicon/makers.py` names when a chip is made for that maker, and run or read there:
- wafer.space: https://github.com/wafer-space/gf180mcu-project-template and https://github.com/wafer-space/gf180mcu-precheck (Apache-2.0)
- Tiny Tapeout: https://github.com/TinyTapeout/tt-support-tools and https://github.com/TinyTapeout/ttsky-verilog-template (Apache-2.0)

They import qrcode (BSD-3-Clause), Pillow (MIT-CMU), gdstk (BSL-1.0), NumPy (BSD-3-Clause), PyYAML (MIT), GitPython (BSD-3-Clause) and
yowasp-yosys (ISC), which the user installs beside LibreLane. None of this is in this repository, but for one table of facts:
`kicad_mcp/data/silicon/modules.json` has the pin assignment of wafer.space's chip-on-board modules, read from the boards in
https://github.com/wafer-space/chip-on-board-wire-bonded-pcbs (Apache-2.0).

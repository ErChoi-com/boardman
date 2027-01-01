# Setup

`python3 install.py` (Windows: `py install.py`) installs what boardman needs to draw, check, route and order a board. The rest comes
[when it is needed](#installed-when-it-is-needed). Any Python from 3.9 on can start it. On Windows without Python: `winget install Python.Python.3.12` first.

- `python3 install.py dev`: for working on boardman itself, all that its tests need too.
- `python3 install.py firmware avr`: these groups too. Single items of the list below work as well. `all`: everything.
- `python3 install.py --check`: changes nothing, says what is there, too old or missing, and what that blocks.
- `python3 install.py --dry-run`: changes nothing, says what would be installed, what it downloads and where it goes.

## Installed when it is needed

A compiler, a simulator or the Pico SDK is installed when a call first needs it, one item with what it needs itself, not a whole group.
What isn't there blocks nothing else.

- **In Claude Code,** and other clients that can ask you something, boardman asks: what, how much to download, how much on the disk. Yes installs it
  with `install.py`, and the call goes on. No leaves everything as it is, and it isn't asked again until the server is started again or you ask
  for it.
- **In other clients** the answer has the same facts, and Claude asks you. After your yes it calls the tool `install`.
- **In a terminal,** as with README's example and the test bench, `install.py` shows its plan and asks.
- **Administrator rights:** what comes from apt needs them (the AVR compiler, gdb, Verilator and the FPGA tools). Where `sudo` wants a password, boardman
  can't type it, so the answer has the line for your terminal. Then make the same call again; nothing has to be started anew.
- **One that fails** is named with the reason, and is offered again at the next call.

To have it all before you need it, on a plane for example, name the groups below.

## The groups

What each one adds to the usual install, on Ubuntu 24.04:

<!-- the groups, from dependencies.json, by scripts/write_setup.py -->
| Group | Download | On the disk | For |
|---|---|---|---|
| the usual: `boards` | 287 MB | 1.5 GB | drawing, placing, routing, checking and ordering boards; voltages and stress |
| `simulation` | 73 MB | 215 MB | compiled STM32 firmware running on the board, the test bench |
| `firmware` | 156 MB | 398 MB | compiling firmware for STM32 |
| `avr` | 40 MB | 186 MB | compiling and running firmware for ATmega and ATtiny |
| `pico` | 201 MB | 625 MB | compiling and running firmware for the RP2040 |
| `projects` | 98 MB | 546 MB | firmware folders of PlatformIO, Arduino, CMake and make |
| `models3d` | 280 MB | 3.4 GB | parts with a body in 3D renders and STEP files |
| `extras` | 19 MB | 55 MB | register tables from a datasheet's PDF, and editing the board that is open in KiCad |
| `chips` | 84 MB | 305 MB | chips of your own in Verilog, simulated on a board |
| `fpga` | 149 MB | 770 MB | such a chip on an FPGA |
| `layout` | 1.0 GB | 5.5 GB | the layout of such a chip, as a chip maker takes it |
| `dev` | 672 MB | 2.7 GB | working on boardman itself: all but `models3d` and `layout`, and what only its tests need |
| `browser` | 308 MB | 755 MB | the tests of the demo page, on a computer without Chrome |
<!-- end of the groups -->

On Windows KiCad's installer has the 3D models in it, so `models3d` is there already. `pico` brings `firmware` along.

## What it does

- **It looks first.** What is there and good enough stays as it is, so it can be run again at any time. A program is looked for by its variable (`RENODE`, `VERILATOR`...), on PATH, and where its installer puts it, and
  asked for its version. `--check` says "not told" for one that is there but that boardman itself wouldn't find: run the script once.
- **It asks once,** with the whole plan in view. What needs administrator rights is marked: those can be left out with one answer, or with
  `--no-admin`.
- **System packages** come from apt, winget, Chocolatey or Homebrew, whichever is there. Everything else goes to `~/.boardman/tools` (or
  `BOARDMAN_TOOLS`) and to `.venv` here, and is gone when those folders are deleted.
- **Downloads** are used only if their hash is the one in the list.
- **boardman finds it all by itself:** the script writes `environment.json` in the tools folder, and the server reads that when it starts.
  A variable you set yourself wins. Start the server again after an installation.
- **KiCad's package source** is added only if it has something for this Ubuntu, and taken away again if apt can't use it.
- **One that fails** doesn't stop the others. At the end it is named, with what it blocks, what its installer said, and where to get it by
  hand. The exit code is 1 when anything asked for isn't there. Run the script again to go on.

## Where it was tried

| System | State |
|---|---|
| Ubuntu 24.04 and 26.04 | starting empty: the usual install alone, then every group but `layout`, `dev` and `browser`, with the server and a small job for each (`setup.yml`). All groups on GitHub's Ubuntu 24.04, with the full tests (`tests.yml`) |
| Windows | without KiCad and the compilers: the same groups and jobs, through winget on GitHub's Windows Server 2025. All groups but `layout` through Chocolatey on Windows Server 2022, with the full tests |
| Other Linux | Not tried. Debian gets all but KiCad from its own packages. What the list has no way to install is said to be "not here", and is used if it is there |
| macOS | Not possible yet: KiCad for the Mac brings Python 3.9 (seen with 10.0.8), and the `mcp` package needs 3.10 or newer |

Two of the versions have a reason: `mcp` stays below 2, which renamed FastMCP, and the Python environment is made with the Python that
KiCad's `pcbnew` and `wx` were compiled for, because no other can import both.

## Changing the list

A new dependency, another version or another source is an edit of [dependencies.json](../dependencies.json); the script names none of
them. Then run `python scripts/write_setup.py`, which writes the sizes in README, the two tables on this page, `requirements.txt` and
`requirements-test.txt`. `tests/test_install.py` fails when that was forgotten, and the test runs on GitHub install from the same list.

An item says what it is, how to find it, and how to get it:

| Word | Means |
|---|---|
| `title`, `for`, `group`, `site` | what it is, what is blocked without it, with which others it is installed, where to get it by hand |
| `tested`, `min`, `below` | the version boardman's tests ran with, and the versions that are taken as they are |
| `needs`, `comes_with` | items that must be there first; the item that brings this one along |
| `only`, `on` | the systems it is for; what is different on each system. The narrowest name wins: `ubuntu-24.04-x86_64`, `ubuntu-24.04`, `ubuntu`, `debian`, `linux`, `windows`, `macos` |
| `program` | the program's name (`a\|b`: either; a list: all) |
| `known`, `in` | folders it may be in when it isn't on PATH: those where boardman looks by itself, and others, which it has to be told of |
| `folder`, `has`; `file` | a folder and a file that must be in it; or files, of which one is enough, unless `all` |
| `packages` | Python packages in `.venv` |
| `version`, `version_is` | what to call the program with to hear its version, and the pattern of that |
| `code`, `code_fails` | Python that this program must be able to run, and what it means if it can't (`broken`, or `missing`) |
| `env`, `set`, `path`, `by_path` | the variable that names the item; others to set; `false` for a program that must not go on PATH; `false` for one that boardman doesn't look for there |
| `get` | ways to install it; the first one that this computer has the installer for is taken |
| `down`, `mb` | what it downloads, and what it takes on the disk, in MB, after the items before it |

| Way in `get` | Means |
|---|---|
| `apt`, `winget`, `choco`, `brew` | packages of that installer; `version` pins one, `repository` adds a source with its key |
| `download` with `hash`, `to`, `strip`, `leave` | an archive, unpacked into its own folder, without the `strip` folders around it (1) and what matches the pattern `leave` |
| `deb` with `hash` | a package file for apt |
| `git` with `at`, `to`, `submodules` | one commit or tag, without the history, and those of its submodules that are named |
| `venv` with `from`, `must`, `pip` | a Python environment, made with the first of these Pythons that can run `must`, and packages in it |
| `copy` with `to`; `run` | files that are missing there; commands |
| `then` | commands after any of these |

`jobs` is README's list of what only some work needs: the `job`, what `brings` it about, its `items`, and what it is counted `beside`.

`{names}` in curly brackets are the `folders` at the top of the file, or where another item was found: `{renode}`, and `{kicad:dir}` for the
folder that KiCad's program is in. A folder with several places means any of them; with `first`, only the first one that applies.

## Running the tests

`python3 install.py dev` first, and before reading a failure as a bug: most failures on a fresh machine are a missing tool. It leaves out
KiCad's 3D models and the chip layout tools, which few tests use: those say they are skipped, and name the command. Then
`.venv/bin/python tests/run_tests.py`, or `pytest`. `test_run_firmware` downloads three of Renode's own test programs (about 1.7 MB) into
`~/.kicad-mcp/elf` (or `KICAD_MCP_ELF_DIR`) on its first run. `test_board_e2e` takes a board from its netlist to an order package and a
Renode run, one stage per test (about 15 minutes).

## Everything on the list

<!-- from dependencies.json, by scripts/write_setup.py -->
| Name | Group | What | Needed for | Tested with | Ubuntu, Debian | Windows |
|---|---|---|---|---|---|---|
| `kicad` | `boards` | KiCad 10 (`kicad-cli` and the `pcbnew` Python module) | everything | 10.0.9 | apt: kicad kicad-symbols kicad-footprints kicad-templates (Ubuntu only) | winget: KiCad.KiCad, or choco: kicad |
| `venv-module` | `boards` | Python's venv module | everything |  | apt: python3-venv | - |
| `python` | `boards` | Python environment in `.venv`, on the Python that KiCad's `pcbnew` is built for | everything | 3.12 | pip | pip |
| `packages` | `boards` | Python packages | everything |  | pip | pip |
| `library-tables` | `boards` | KiCad's library tables, which it copies itself when it is first opened | everything |  | a copy of KiCad's | a copy of KiCad's |
| `pdf` | `extras` | pdfplumber | register tables from a datasheet's PDF |  | pip | pip |
| `live` | `extras` | kicad-python | editing the board that is open in KiCad |  | pip | pip |
| `ngspice` | `boards` | ngspice as a shared library (`libngspice`) | voltage, stress and design checks, `cosimulate` | 42 | apt: libngspice0 | comes with kicad |
| `renode` | `simulation` | Renode | `run_firmware`, `renode`, `cosimulate` and the test bench on STM32 | 1.17.1 | the maker's download | the maker's download |
| `node` | `avr` | Node.js | ATmega328P, ATtiny85 and RP2040 firmware | 22 | apt: nodejs | winget: OpenJS.NodeJS.LTS, or choco: nodejs-lts |
| `avr8js` | `avr` | avr8js | ATmega328P and ATtiny85 firmware | 0.21.1 | its own command | its own command |
| `rp2040js` | `pico` | rp2040js | RP2040 / Raspberry Pi Pico firmware | 1.4.4 | its own command | its own command |
| `arm-gcc` | `firmware` | ARM GCC (`arm-none-eabi-gcc`) with the C and C++ libraries of Cortex-M0 to M7, M23 and M33 | firmware for STM32 and other Arm chips | 13.3 | the maker's download | the maker's download |
| `avr-gcc` | `avr` | AVR GCC and avr-libc | firmware for ATmega and ATtiny | 7.3.0 | apt: gcc-avr avr-libc | the maker's download |
| `gdb` | `firmware` | the chip's gdb, or `gdb-multiarch` | a call stack with arguments and values in `renode` (guessed frames without) | 15.0 | apt: gdb-multiarch | comes with arm-gcc |
| `st-files` | `dev` | ST's start-up code and register names | the tests of new STM32 projects (a project fetches its own chip's by itself) |  | its own command | its own command |
| `models3d` | `models3d` | KiCad's 3D model library | 3D renders and STEP exports (`check_3d_models` names any part drawn without one) | 10.0.9 | apt: kicad-packages3d (Ubuntu only) | comes with kicad |
| `make` | `projects` | make | folders with a Makefile |  | apt: make | winget: ezwinports.make, or choco: make |
| `cmake` | `projects` | CMake | folders with a CMakeLists.txt, RP2040 projects |  | apt: cmake | winget: Kitware.CMake, or choco: cmake |
| `ninja` | `projects` | Ninja | does CMake's work |  | apt: ninja-build | winget: Ninja-build.Ninja, or choco: ninja |
| `git` | `pico` | git | fetching the Pico SDK and the chip makers' files |  | apt: git | winget: Git.Git, or choco: git |
| `arduino-cli` | `projects` | arduino-cli with its AVR core (`arduino:avr`) | Arduino sketches | 1.3.1 | the maker's download | the maker's download |
| `platformio` | `projects` | PlatformIO, in a Python environment of its own | PlatformIO folders | 6.2.0 | pip | pip |
| `pico-sdk` | `pico` | the Pico SDK, with the part for USB; `git submodule update --init` in its folder fetches those for Wi-Fi and Bluetooth | RP2040 projects | 2.1.1 | git | git |
| `arm-libstdc++` | `pico` | the C++ library for ARM GCC | RP2040 projects and C++ firmware |  | comes with arm-gcc | comes with arm-gcc |
| `msys2` | `chips` | MSYS2, which has the next ones for Windows | chips of your own on Windows |  | - | winget: MSYS2.MSYS2, or choco: msys2 |
| `verilator` | `chips` | Verilator and the GNU C++ compiler | `create(own_chip=...)`, `check(own_chip=...)`, `chips=`: docs/own-chips.md | 5.020 | apt: verilator g++ | its own command |
| `fpga-ice40` | `fpga` | FPGA tools for the iCE40: Yosys, nextpnr and IceStorm | `stage='fpga'` for an iCE40: docs/own-chips.md | 0.33 | apt: yosys nextpnr-ice40 fpga-icestorm | its own command |
| `fpga-ecp5` | `fpga` | FPGA tools for the ECP5: Yosys, nextpnr and Project Trellis | `stage='fpga'` for an ECP5: docs/own-chips.md | 0.33 | apt: yosys nextpnr-ecp5 fpga-trellis | its own command |
| `librelane` | `layout` | LibreLane | `stage='layout'` and `'chip'`: docs/own-chips.md; on Windows only inside WSL 2, not tried yet | 3.1.1 | pip | - |
| `chip-kit` | `layout` | the GF180MCU chip kit, the version LibreLane is made for | `stage='layout'` and `'chip'` |  | its own command | - |
| `klayout` | `layout` | KLayout 0.30 or newer | the chip kit's own rule check | 0.30.14 | the maker's package | - |
| `test-packages` | `dev` | pytest and what the tests read with | `tests/run_tests.py`, `pytest` |  | pip | pip |
| `browser` | `browser` | Playwright's Chromium, the one without a window | the visual check |  | its own command | its own command |
| `display` | `dev` | `xvfb`, a screen that isn't there | the tests of `live` (skipped without; Linux only) | 21.1 | apt: xvfb | - |
| `tinyusb` | `dev` | TinyUSB, newer than the Pico SDK's | the RP2040's USB tests | 7b6a802 | git | - |
| `libopencm3` | `dev` | libopencm3, built | two USB tests with a driver boardman didn't write | a3977e1 | git | - |
| `usb-host` | `dev` | QEMU, busybox, zstd and cpio | a stock Linux as the simulated board's USB host |  | apt: qemu-system-x86 busybox-static zstd cpio | - |
<!-- end of what is written from dependencies.json -->

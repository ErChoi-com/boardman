# Setup

`python3 install.py` installs everything boardman uses from elsewhere. README says how to call it; this page says what it does, and how
to change its list.

## What it does

- **It looks first.** A program is looked for by its variable (`RENODE`, `VERILATOR`...), on PATH, and where its installer puts it, and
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
| Ubuntu 24.04 and 26.04 | starting empty: every group but `layout` and `tests`, then the server and a small job for each (`setup.yml`). All groups on GitHub's Ubuntu 24.04, with the full tests (`tests.yml`) |
| Windows | without KiCad and the compilers: the same groups and jobs, through winget on GitHub's Windows Server 2025. All groups but `layout` through Chocolatey on Windows Server 2022, with the full tests |
| Other Linux | Not tried. Debian gets all but KiCad from its own packages. What the list has no way to install is said to be "not here", and is used if it is there |
| macOS | Not possible yet: KiCad for the Mac brings Python 3.9 (seen with 10.0.8), and the `mcp` package needs 3.10 or newer |

Two of the versions have a reason: `mcp` stays below 2, which renamed FastMCP, and the Python environment is made with the Python that
KiCad's `pcbnew` was compiled for, because no other can import it.

## Changing the list

A new dependency, another version or another source is an edit of [dependencies.json](../dependencies.json); the script names none of
them. Then run `python scripts/write_setup.py`, which writes README's table, the table below, `requirements.txt` and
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
| `mb` | what it takes on the disk |

| Way in `get` | Means |
|---|---|
| `apt`, `winget`, `choco`, `brew` | packages of that installer; `version` pins one, `repository` adds a source with its key |
| `download` with `hash`, `to`, `strip` | an archive, unpacked into its own folder, without the `strip` folders around it (1) |
| `deb` with `hash` | a package file for apt |
| `git` with `at`, `to`, `submodules` | one commit or tag, without the history; its submodules too |
| `venv` with `from`, `must`, `pip` | a Python environment, made with the first of these Pythons that can run `must`, and packages in it |
| `copy` with `to`; `run` | files that are missing there; commands |
| `then` | commands after any of these |

`{names}` in curly brackets are the `folders` at the top of the file, or where another item was found: `{renode}`, and `{kicad:dir}` for the
folder that KiCad's program is in. A folder with several places means any of them; with `first`, only the first one that applies.

## Everything on the list

<!-- from dependencies.json, by scripts/write_setup.py -->
| Name | What | Needed for | Tested with | Ubuntu, Debian | Windows |
|---|---|---|---|---|---|
| `kicad` | KiCad 10 (`kicad-cli` and the `pcbnew` Python module) | everything | 10.0.9 | apt: kicad kicad-symbols kicad-footprints kicad-templates (Ubuntu only) | winget: KiCad.KiCad, or choco: kicad |
| `venv-module` | Python's venv module | everything |  | apt: python3-venv | - |
| `python` | Python environment in `.venv`, on the Python that KiCad's `pcbnew` is built for | everything | 3.12 | pip | pip |
| `packages` | Python packages | everything |  | pip | pip |
| `library-tables` | KiCad's library tables, which it copies itself when it is first opened | everything |  | a copy of KiCad's | a copy of KiCad's |
| `ngspice` | ngspice as a shared library (`libngspice`) | voltage, stress and design checks, `cosimulate` | 42 | apt: libngspice0 ngspice | comes with kicad |
| `renode` | Renode | `run_firmware`, `renode`, `cosimulate` and the test bench on STM32 | 1.17.1 | the maker's download | the maker's download |
| `node` | Node.js | ATmega328P, ATtiny85 and RP2040 firmware | 22 | apt: nodejs | winget: OpenJS.NodeJS.LTS, or choco: nodejs-lts |
| `avr8js` | avr8js | ATmega328P and ATtiny85 firmware | 0.21.1 | its own command | its own command |
| `rp2040js` | rp2040js | RP2040 / Raspberry Pi Pico firmware | 1.4.4 | its own command | its own command |
| `arm-gcc` | ARM GCC (`arm-none-eabi-gcc`) and newlib | firmware for STM32 and other Arm chips; the end-to-end, co-simulation and firmware tests | 13.2 | apt: gcc-arm-none-eabi libnewlib-arm-none-eabi | the maker's download |
| `avr-gcc` | AVR GCC and avr-libc | firmware for ATmega and ATtiny; the AVR tests (skipped without) | 7.3.0 | apt: gcc-avr avr-libc | the maker's download |
| `gdb` | the chip's gdb, or `gdb-multiarch` | a call stack with arguments and values in `renode` (guessed frames without) | 15.0 | apt: gdb-multiarch | comes with arm-gcc |
| `st-files` | ST's start-up code and register names | new STM32 projects (fetched at the first one otherwise) |  | its own command | its own command |
| `models3d` | KiCad's 3D model library | 3D renders and STEP exports (`check_3d_models` names any part drawn without one) | 10.0.9 | apt: kicad-packages3d (Ubuntu only) | comes with kicad |
| `make` | make | folders with a Makefile |  | apt: make | winget: ezwinports.make, or choco: make |
| `cmake` | CMake | folders with a CMakeLists.txt, RP2040 projects |  | apt: cmake | winget: Kitware.CMake, or choco: cmake |
| `ninja` | Ninja | does CMake's work |  | apt: ninja-build | winget: Ninja-build.Ninja, or choco: ninja |
| `git` | git | fetching the Pico SDK and the chip makers' files |  | apt: git | winget: Git.Git, or choco: git |
| `arduino-cli` | arduino-cli with its AVR core (`arduino:avr`) | Arduino sketches | 1.3.1 | the maker's download | the maker's download |
| `platformio` | PlatformIO, in a Python environment of its own | PlatformIO folders | 6.2.0 | pip | pip |
| `pico-sdk` | the Pico SDK | RP2040 projects | 2.1.1 | git | git |
| `arm-libstdc++` | the C++ library for ARM GCC | RP2040 projects and C++ firmware |  | apt: libstdc++-arm-none-eabi-newlib | comes with arm-gcc |
| `msys2` | MSYS2, which has the next ones for Windows | chips of your own on Windows |  | - | winget: MSYS2.MSYS2, or choco: msys2 |
| `verilator` | Verilator and the GNU C++ compiler | `create(own_chip=...)`, `check(own_chip=...)`, `chips=`: docs/own-chips.md | 5.020 | apt: verilator g++ | its own command |
| `fpga-ice40` | FPGA tools for the iCE40: Yosys, nextpnr and IceStorm | `stage='fpga'` for an iCE40: docs/own-chips.md | 0.33 | apt: yosys nextpnr-ice40 fpga-icestorm | its own command |
| `fpga-ecp5` | FPGA tools for the ECP5: Yosys, nextpnr and Project Trellis | `stage='fpga'` for an ECP5: docs/own-chips.md | 0.33 | apt: yosys nextpnr-ecp5 fpga-trellis | its own command |
| `librelane` | LibreLane | `stage='layout'` and `'chip'`: docs/own-chips.md; on Windows only inside WSL 2, not tried yet | 3.1.1 | pip | - |
| `chip-kit` | the GF180MCU chip kit, the version LibreLane is made for | `stage='layout'` and `'chip'` |  | its own command | - |
| `klayout` | KLayout 0.30 or newer | the chip kit's own rule check | 0.30.14 | the maker's package | - |
| `test-packages` | pytest and what the tests read with | `tests/run_tests.py`, `pytest` |  | pip | pip |
| `browser` | Playwright's Chromium | the visual check |  | its own command | its own command |
| `kicad-demos` | KiCad's demo boards | one test and `benchmarks/route_bench.py` |  | apt: kicad-demos (Ubuntu only) | - |
| `arduino-core` | Arduino's AVR core as source | the AVR tests (skipped without) | 1.8.6 | apt: arduino-core-avr | git |
| `display` | `xvfb`, a screen that isn't there | the tests of `live` (skipped without; Linux only) | 21.1 | apt: xvfb | - |
| `pico-examples` | the Pico SDK's examples | the RP2040 tests (skipped without; so far run on Linux only) | 2.1.1 | git | - |
| `tinyusb` | TinyUSB | the RP2040's USB tests | 7b6a802 | git | - |
| `libopencm3` | libopencm3, built | two USB tests with a driver boardman didn't write | a3977e1 | git | - |
| `usb-host` | QEMU, busybox, zstd and cpio | a stock Linux as the simulated board's USB host |  | apt: qemu-system-x86 busybox-static zstd cpio | - |
| `java` | Java 21 or newer | the Freerouting column of `benchmarks/route_bench.py` (archived runner), with its JAR at `~/.kicad-mcp/freerouting.jar` (or `FREEROUTING_JAR`), or Docker | 21 | apt: openjdk-21-jre-headless | winget: EclipseAdoptium.Temurin.21.JRE, or choco: temurin21jre |
<!-- end of what is written from dependencies.json -->

# Boardman

**Run your firmware on your circuit before the board exists.**

You draw a board in KiCad 10 and compile its firmware. Boardman runs the two together: the circuit in ngspice, the code on a simulated
microcontroller, straight from the schematic. Press a button and its contacts bounce, the pin's voltage moves, your code reads it, and the
simulated PC gets the USB report.

![A simulated run of the gamepad: a stick push, a bouncing button press and a rumble request, with the pin voltages, the motor current and what the PC received](docs/images/gamepad-run.svg)

*The [gamepad example](examples/gamepad-two-stick/README.md): its KiCad circuit and its compiled firmware, simulated together. You can
[run this yourself](#try-it).*

Boardman is an MCP server: a set of tools that Claude uses while you say what you want. It is for people who design small microcontroller boards
and want to find the mistakes before they pay for the board.

## What it does

- **Runs firmware on the circuit you drew.** Your compiled file, unchanged, for many STM32s, the ATmega328P, the ATtiny85 and the RP2040.
  You can also [write the firmware](docs/firmware-projects.md) and step through it here.
- **Checks the design.** KiCad's own rule checks, then voltages, overloaded parts, voltage lost in the copper, and the firmware's pins against
  the schematic.
- **Draws and lays out the board.** From a list of parts and connections to a schematic, a routed board and the order files for JLCPCB.
- **Tries chips of your own.** Write one in Verilog, run firmware against it on a board, then fit it to an FPGA or lay it out:
  [your own chips](docs/own-chips.md).

![3D picture of the gamepad's board, with two thumbsticks, buttons and a USB-C socket](docs/images/gamepad-board.png)

*The gamepad's board, placed and routed with boardman, drawn by KiCad. The thumbsticks, the USB socket, the buttons
and the motor's wires are simple stand-in shapes.*

## Try it

This example needs no Claude. Of the [setup](#setup) it needs KiCad 10, ngspice, Renode, the ARM compiler and the Python packages. Then, in the
`boardman` folder (on Windows in Git Bash, with `.venv/Scripts/python.exe`):

```bash
.venv/bin/python examples/gamepad-two-stick/play.py
```

It builds the gamepad's firmware, runs it on the gamepad's circuit for 80 simulated milliseconds, and prints what happened. That takes about
half a minute.

```text
 10.0 ms  you push the left stick to 30 % of its track (the middle is 50 %)
 11.5 ms    the PC receives X = 78
 12.5 ms    the PC receives X = 77
 20.0 ms  you press A; its contacts bounce for 3 ms
 28.5 ms    the PC receives A pressed
 40.0 ms  the PC asks for full rumble
 42.0 ms    the firmware switches the motor on: up to 227 mA
 42.0 ms    the 5 V rail dips from 4.97 to 4.71 V
 42.5 ms    the PC receives Y = 128, RX = 127, RY = 128
```

- **The stick** reads 77 of 255, which is the 30 % it was pushed to.
- **The button** bounces, yet the PC gets one press: the firmware waits until the contact has been still for 5 ms.
- **The motor** pulls the supply down by about a quarter of a volt, and three other stick readings move by one step.

Add a file name, such as `run.svg`, to get the picture at the top of this page.

To play with it yourself, open the board in your browser, then hold its buttons and drag its sticks. Run the example first, because it builds
the firmware. This page runs the firmware alone, without the circuit:

```bash
.venv/bin/python -m kicad_mcp.bench examples/gamepad-two-stick/board examples/gamepad-two-stick/firmware/out/gamepad.elf
```

With Claude, ask for what you want to know, for example: "Run the gamepad example's circuit and firmware together. Does a press of A still count
once if the contacts bounce for 3 ms and USB gives only 4.4 V?"

## What is proven, and what isn't

- **No board made with boardman has been built and measured yet.** Every figure on this page is simulated.
- **The simulation is tested against calculations,** such as the exact solution of a filter fed by a PWM signal. The
  [test runs](https://github.com/ErChoi-com/boardman/actions/workflows/tests.yml) are public, on Linux and Windows.
- **What a schematic doesn't say is a typical figure.** The gamepad's motor, USB cable and button contacts are such guesses.
- **The simulated PC is there for two chips only:** the STM32F042 and the STM32F072. An RP2040's USB can be taken by a real Linux PC instead, see
  [docs/usb-real-drivers.md](docs/usb-real-drivers.md).
- **It is slower than real time.** A second with a motor running takes many minutes.
- **Neither example board is ready to order.** The gamepad's thumbstick footprint hasn't been checked against its datasheet, and
  [NodeX-F407](examples/NodeX-F407/DO_NOT_ORDER.txt) joins connections that should be separate.
- **Known gaps are written down:** [limits](docs/limits.md) and [faults](docs/known-faults.md).

## Setup

**Install every dependency first, before running the server or the tests.** The tools call
KiCad, ngspice, Renode and the ARM compiler as programs or libraries; a test that needs one that is
missing fails and names it.

| Needed for | What | Tested with |
|---|---|---|
| everything | KiCad 10: `kicad-cli` and the `pcbnew` Python module | 10.0.9 |
| everything | Python matching KiCad's build (`pcbnew` is compiled for it) | 3.12 on Linux, KiCad's bundled Python on Windows |
| voltage, stress and design checks | ngspice as a shared library (`libngspice`) | 42 |
| `run_firmware`, the end-to-end test | Renode | 1.17.1 |
| the end-to-end, co-simulation and firmware tests (they build their firmware) | ARM GCC (`arm-none-eabi-gcc`) and newlib | 13.2 |
| compiling firmware: new projects and your own folders | the compiler for the chip, see [docs/firmware-projects.md](docs/firmware-projects.md) | ARM GCC 13.2, AVR GCC 7.3.0, CMake, make |
| the tests of other tools' folders (skipped without) | arduino-cli with its `arduino:avr` core, PlatformIO, make, CMake, Ninja | 1.3.1, 6.2.0 |
| ATmega328P / ATtiny85 firmware | Node.js, and avr8js: `python -m kicad_mcp.fwsim` fetches it | 22, 0.21.1 |
| RP2040 / Raspberry Pi Pico firmware | Node.js, and rp2040js: the same command fetches it | 22, 1.4.4 |
| a call stack with arguments and values in `renode` (guessed frames without) | the chip's gdb, or `gdb-multiarch` | 15.0 |
| the tests of `live` (skipped without; Linux only) | `xvfb` | 21.1 |
| the AVR tests (skipped without) | `gcc-avr avr-libc arduino-core-avr` | 7.3.0, 2.0.0, 1.8.6 |
| the RP2040 tests (skipped without; so far run on Linux only) | ARM GCC, CMake, Ninja, and `PICO_SDK_PATH`, `PICO_EXAMPLES_PATH`: checkouts of both; for its USB `TINYUSB_PATH`, a TinyUSB checkout | 2.1.1, 7b6a802 |
| optional: the Freerouting column of `benchmarks/route_bench.py` (archived runner) | Freerouting: Java 21+ and its JAR at `~/.kicad-mcp/freerouting.jar` (or `FREEROUTING_JAR`), or Docker | OpenJDK 21 |
| 3D renders and STEP exports (`check_3d_models` names any part drawn without one) | KiCad's 3D model library: `kicad-packages3d` on Linux, already in the Windows and macOS installers; `KICAD10_3DMODEL_DIR` points at it | 10.0.9 |
| chips of your own (`create(own_chip=...)`, `check(own_chip=...)`, `chips=`) | Verilator and the GNU C++ compiler: `docs/own-chips.md` | 5.020 on Linux |
| such a chip on an FPGA (`stage='fpga'`) | Yosys, nextpnr, and IceStorm for an iCE40 or Project Trellis for an ECP5: `docs/own-chips.md` | 0.33, 0.6, 20230218, 1.4 on Linux |
| the layout of such a chip (`stage='layout'`, `'chip'`); on Windows only inside WSL 2, not tried yet | LibreLane with its GF180MCU or another kit (about 2 GB), git for the makers' files, and KLayout 0.30 or newer: `docs/own-chips.md` | 3.1.1 on Linux |
| tests | `requirements-test.txt` (pytest, playwright) and `coverage` | |

Ubuntu 24.04:

```bash
sudo add-apt-repository ppa:kicad/kicad-10.0-releases && sudo apt update
sudo apt install kicad kicad-symbols kicad-footprints kicad-templates kicad-demos kicad-packages3d ngspice libngspice0 \
  gcc-arm-none-eabi libnewlib-arm-none-eabi python3.12-venv verilator g++ \
  yosys nextpnr-ice40 fpga-icestorm nextpnr-ecp5 fpga-trellis
# Renode: the .deb from https://github.com/renode/renode/releases (renode_1.17.1_amd64.deb)
sudo apt install ./renode_1.17.1_amd64.deb
export KICAD10_3DMODEL_DIR=/usr/share/kicad/3dmodels   # where kicad-packages3d puts the models
# optional: sudo apt install openjdk-21-jre
git clone https://github.com/ErChoi-com/boardman && cd boardman
python3.12 -m venv --system-site-packages .venv          # system-site-packages: so pcbnew imports
.venv/bin/python -m pip install -r requirements.txt -r requirements-test.txt coverage
claude mcp add kicad --scope user -- "$PWD/.venv/bin/python" "$PWD/server.py"
```

On first use KiCad needs its library tables: open KiCad once, or copy `sym-lib-table` and
`fp-lib-table` from `/usr/share/kicad/template/` to `~/.config/kicad/10.0/`.

Windows (PowerShell):

```powershell
git clone https://github.com/ErChoi-com/boardman
cd boardman
& "C:\Program Files\KiCad\10.0\bin\python.exe" -m venv --system-site-packages .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-test.txt coverage
claude mcp add kicad --scope user -- "$PWD\.venv\Scripts\python.exe" "$PWD\server.py"
```

KiCad's Windows install includes ngspice. Renode: the portable build from
https://github.com/renode/renode/releases (tested with 1.17.1), with `RENODE` set to its folder or
executable, or on PATH. ARM GCC: Arm's GNU toolchain (tested with 13.2.rel1) from
https://developer.arm.com/downloads/-/arm-gnu-toolchain-downloads, its `bin` folder on PATH.

The venv is built on KiCad's Python so `pcbnew` imports. Keep `mcp<2`: version 2 renamed FastMCP.

Test bench by hand: `.venv/bin/python -m kicad_mcp.bench <board folder> <firmware.elf>` (Windows:
`.venv\Scripts\python.exe`) opens the board's page in the browser (pins.json beside the ELF is found by
itself), e.g. `python -m kicad_mcp.bench tests/testdata/gamepad/board tests/testdata/gamepad/firmware/gamepad.elf`.
Hold a button on the board picture to press it (shift-click keeps it pressed), drag the thumbstick, set pins
and voltages in the side panel, type into the serial console. On an STM32F042 or F072 a simulated
PC enumerates the board over USB, reads its HID reports and carries a CDC device's serial data; on the other
chips USB isn't simulated. The supply voltage isn't either.

Install every dependency before running the tests, and before reading a failure as a bug: most failures on
a fresh machine are a missing tool. On Linux that includes ngspice (`apt install ngspice libngspice0`; the
simulation, worst-case and stress tests need it; Windows uses the one bundled with KiCad).

Tests: `.venv/bin/python -m playwright install --with-deps chromium` for the visual check (on Windows
without `--with-deps`), then
`.venv/bin/python tests/run_tests.py` (or `pytest`). `test_run_firmware` downloads three of
Renode's own test ELFs (about 1.7 MB) into `~/.kicad-mcp/elf` (or `KICAD_MCP_ELF_DIR`) on first
run. `test_board_e2e` takes the SenseNode-F103 board from its netlist to an order package and a
Renode run, one stage per test (about 15 minutes).

## More

| To | Read |
|---|---|
| see everything it can do, and the usual order of work | [docs/using.md](docs/using.md) |
| start or build firmware, and see which chips run | [docs/firmware-projects.md](docs/firmware-projects.md) |
| design a chip of your own | [docs/own-chips.md](docs/own-chips.md) |
| simulate a sensor that has no model yet | [docs/register-tables.md](docs/register-tables.md) |
| make a model of a whole microcontroller | [modelgen/](modelgen/README.md) |
| find the cheapest part that does the job | [partscore/](partscore/README.md) |
| find your way in the code: `server.py` starts it, `kicad_mcp/` is the server | [MAP.md](MAP.md), [docs/modules.md](docs/modules.md) |

## Built on other people's work

- **The router** is from [copper-kicad-mcp](https://github.com/claynicholson/copper-kicad-mcp) by Clay Nicholson, changed here. The automatic
  placement began there too.
- **The logo import** is from [mixelpixx/KiCAD-MCP-Server](https://github.com/mixelpixx/KiCAD-MCP-Server), and several tools follow its ideas.
- **The simulators** are [ngspice](https://ngspice.sourceforge.io), [Renode](https://github.com/renode/renode),
  [avr8js](https://github.com/wokwi/avr8js) and [rp2040js](https://github.com/wokwi/rp2040js). Drawing, rule checks and 3D pictures are
  [KiCad](https://www.kicad.org)'s.

Exactly what was taken, and under which license, is in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## License

MIT, see [LICENSE](LICENSE). Code from other projects keeps its own license.

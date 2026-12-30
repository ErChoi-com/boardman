# Boardman

**Run your firmware on your circuit before the board exists.**

You draw a board in KiCad 10 and compile its firmware. Boardman runs the two together: the circuit in ngspice, the code on a simulated
microcontroller, straight from the schematic. Press a button and its contacts bounce, the pin's voltage moves, your code reads it, and the
simulated PC gets the USB report.

![Moving picture: A is pressed on the gamepad's board. Below it, step by step, the net BTN_A falls to 0 V on the KiCad sheet, the chip's port sees it, the firmware's lines read and debounce it, the LED's pin rises, and the computer gets a USB report with button 1](docs/images/inside-press-of-a.gif)

*One press of A in the [test bench](docs/bench.md#looking-inside), followed through the schematic, the chip and the firmware. All of it is
simulated, and recorded from one run. On the board it takes 5.5 milliseconds; here it is slowed down to about 20 seconds.*

**[Play with it yourself](https://erchoi-com.github.io/boardman/gamepad.html)**, in your browser, on a computer or a phone. Press the gamepad's buttons, move its sticks, and
follow each through the circuit, the chip and the firmware. It plays back recorded runs of the simulation, one control at a time. The page is
[a single HTML file](docs/demo/gamepad.html); [here is how to make one of your board](docs/bench.md#one-file-to-give-away).

[![The gamepad's page: the left stick is held to the right, the computer receives X = 253, and beside the board the schematic, the chip and the firmware show the line that read it](docs/images/gamepad-demo.jpg)](https://erchoi-com.github.io/boardman/gamepad.html)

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
the firmware. The page starts with the firmware alone; its Circuit button runs the real circuit too, and "Look inside" shows what each press sets off
([the test bench](docs/bench.md)):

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
- **The full simulation is slower than real time.** A second with a motor running takes many minutes. A [quicker one](docs/live-cosim.md)
  runs at about real time, with values that are close to the full one's and not the same.
- **No example board has been ordered.** For the gamepad, [three things](examples/gamepad-two-stick/build-and-measure.md) want a person's
  eye first. [NodeX-F407](examples/NodeX-F407/README.md), the [flight controller](examples/flight-controller/README.md) and the
  [FPGA computer](examples/fpga-computer/README.md) each say what was checked on them, and what wasn't.
- **Known gaps are written down:** [limits](docs/limits.md) and [faults](docs/known-faults.md).

## Setup

One script installs what boardman needs, from the list in [dependencies.json](dependencies.json). Any Python from 3.9 on can start it:

```bash
git clone https://github.com/ErChoi-com/boardman && cd boardman
python3 install.py            # on Windows: py install.py
```

It shows what is missing, how large it is and where it goes, and asks before it installs anything. What is there and good enough stays
as it is, so it can be run again at any time. It ends with the command that adds boardman to Claude Code. On Windows without Python:
`winget install Python.Python.3.12` first.

- `python3 install.py boards chips`: only these groups. `all`: every group. Without a name: the three usual ones.
- `python3 install.py --check`: changes nothing, says what is there, too old or missing, and what that blocks.
- `python3 install.py --dry-run`: changes nothing, says what would be installed.

<!-- from dependencies.json, by scripts/write_setup.py -->
| Group | Size on Ubuntu | For | Has (tested with) |
|---|---|---|---|
| `boards` (usual) | 1.5 GB | drawing, placing, routing, checking and ordering boards | KiCad 10 (10.0.9), Python's venv module, Python environment in .venv, Python packages, KiCad's library tables |
| `simulation` (usual) | 378 MB | voltages and stress, firmware running on the board, the test bench | ngspice as a shared library (42), Renode (1.17.1), Node.js (22), avr8js (0.21.1), rp2040js (1.4.4) |
| `firmware` (usual) | 1.2 GB | compiling firmware for STM32, ATmega and ATtiny | ARM GCC (13.2), AVR GCC and avr-libc (7.3.0), the chip's gdb (15.0), ST's start-up code and register names |
| `models3d` | 3.4 GB | parts with a body in 3D renders and STEP files | KiCad's 3D model library (10.0.9) |
| `projects` | 3.1 GB | RP2040 firmware, and folders of PlatformIO, Arduino, CMake and make | make, CMake, Ninja, git, arduino-cli with its AVR core (1.3.1), PlatformIO (6.2.0), the Pico SDK (2.1.1), the C++ library for ARM GCC |
| `chips` | 340 MB | chips of your own in Verilog, simulated on a board | MSYS2, Verilator and the GNU C++ compiler (5.020) |
| `fpga` | 480 MB | such a chip on an FPGA | FPGA tools for the iCE40 (0.33), FPGA tools for the ECP5 (0.33) |
| `layout` | 3.8 GB | the layout of such a chip, as a chip maker takes it | LibreLane (3.1.1), the GF180MCU chip kit, KLayout 0.30 or newer (0.30.14) |
| `tests` | 1.4 GB | boardman's own tests | pytest and what the tests read with, Playwright's Chromium, KiCad's demo boards, Arduino's AVR core as source (1.8.6), xvfb (21.1), the Pico SDK's examples (2.1.1), TinyUSB (7b6a802), libopencm3 (a3977e1), QEMU |
| `freerouting` | 210 MB | the Freerouting column of `benchmarks/route_bench.py` (archived runner) | Java 21 or newer (21) |
<!-- end of what is written from dependencies.json -->

[docs/setup.md](docs/setup.md) lists every program with where it comes from, the systems this was tried on, and how to add one.

Test bench by hand: `.venv/bin/python -m kicad_mcp.bench <board folder> <firmware.elf>` (Windows:
`.venv\Scripts\python.exe`) opens the board's page in the browser (pins.json beside the ELF is found by
itself), e.g. `python -m kicad_mcp.bench tests/testdata/gamepad/board tests/testdata/gamepad/firmware/gamepad.elf`.
The page has the controls and displays that suit the board and its program (buttons, sticks, sensors, gauges, displays, plots, serial
text), which can be moved, changed and added to; Circuit runs the board's real circuit behind the same page, and Look inside
shows what a press sets off in the circuit, the chip and the firmware's source. See
[docs/bench.md](docs/bench.md). On an STM32F042 or F072 a simulated PC enumerates the board over USB, reads its HID reports and
carries a CDC device's serial data. An RP2040's USB goes to [Linux's own drivers](docs/usb-real-drivers.md); on the other chips USB isn't simulated.

**Install every dependency before running the tests** (`python3 install.py all`), and before reading a failure as a bug: most failures
on a fresh machine are a missing tool.

Tests: `.venv/bin/python tests/run_tests.py` (or `pytest`). `test_run_firmware` downloads three of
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
| see how a board's parts find their places | [docs/arrange-board.md](docs/arrange-board.md), [docs/auto-place.md](docs/auto-place.md) |
| see what is still to do | [docs/todo.md](docs/todo.md) |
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

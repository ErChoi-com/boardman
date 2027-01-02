# Boardman

**Run your firmware on your circuit before the board exists.**

You draw a board in KiCad 10 and compile its firmware. Boardman runs the two together: the circuit in ngspice, the code on a simulated
microcontroller, straight from the schematic. Press a button and its contacts bounce, the pin's voltage moves, your code reads it, and the
simulated PC gets the USB report.

![Moving picture: A is pressed on the gamepad's board. Below it, step by step, the net BTN_A falls to 0 V on the KiCad sheet, the chip's port sees it, the firmware's lines read and debounce it, the LED's pin rises, and the computer gets a USB report with button 1](docs/images/inside-press-of-a.gif)

*One press of A in the [test bench](docs/bench.md#looking-inside), followed through the schematic, the chip and the firmware. All of it is
simulated, and recorded from one run. On the board it takes 5.5 milliseconds; here it is slowed down to about 20 seconds.*

**Play with it yourself:** [the gamepad in one HTML file](docs/demo/gamepad.html). Download it (the arrow at the top right of that page) and open
it in a browser, on a computer or a phone. Press its buttons, move its sticks, and follow each through the circuit, the chip and the firmware. It
needs nothing installed. It plays back recorded runs of the simulation; [how to make one of your board](docs/bench.md#one-file-to-give-away).

[![The gamepad's page: the left stick is held to the right, the computer receives X = 253, and beside the board the schematic, the chip and the firmware show the line that read it](docs/images/gamepad-demo.jpg)](docs/demo/gamepad.html)

Boardman is an MCP server: a set of tools that Claude uses while you say what you want. It is for people who design small microcontroller boards
and want to find the mistakes before they pay for the board.

- **Runs firmware on the circuit you drew.** Your compiled file, unchanged, for many STM32s, the ATmega328P, the ATtiny85 and the RP2040.
- **Checks the design.** KiCad's own rule checks, then voltages, overloaded parts, voltage lost in the copper, and the firmware's pins against
  the schematic.
- **Draws and lays out the board.** From a list of parts and connections to a schematic, a routed board and the order files for JLCPCB.
- **Tries chips of your own,** written in Verilog: [your own chips](docs/own-chips.md).

## Install

You need Ubuntu (24.04 or newer) or Windows, git, and any Python from 3.9 on.

```bash
git clone --depth 1 https://github.com/ErChoi-com/boardman && cd boardman
python3 install.py            # on Windows: py install.py
```

<!-- from dependencies.json, by scripts/write_setup.py -->
**Everyone needs** [KiCad 10](https://www.kicad.org), ngspice and a few Python packages. The script gets them: 290 MB to download on Ubuntu
(1.5 GB on the disk) and 1.0 GB on Windows, most of it KiCad (250 MB and 970 MB).

**Only some work needs** one of these. Boardman asks when yours first does, and installs it after your yes. Downloads on Ubuntu, and on Windows in brackets:

- **Running STM32 firmware:** Renode, the simulator, 73 MB (117 MB)
- **Compiling for STM32:** Arm's compiler, 147 MB (298 MB)
- **Raspberry Pi Pico:** Arm's compiler and, beside it, the Pico SDK, CMake and rp2040js, 39 MB more (79 MB)
- **ATmega and ATtiny:** avr-gcc and avr8js, 40 MB (85 MB)
- **Arduino sketches:** arduino-cli, 82 MB (100 MB)
- **Your own chips in Verilog, also on an FPGA:** Verilator, Yosys and the FPGA tools, 149 MB (590 MB)
- **Laying such a chip out for a chip maker:** LibreLane, a chip kit and KLayout, 992 MB (Linux only)

**To work on boardman itself,** `python3 install.py dev` gets what its tests need: 657 MB (1.3 GB).
<!-- end of what is written from dependencies.json -->

The script asks before it installs anything, leaves what you have as it is, and ends with the command that adds boardman to Claude Code.
[Everything it can install, with versions and sizes](docs/setup.md).

## Try it

This needs no Claude. It runs the gamepad's firmware on its circuit for 80 simulated milliseconds, in about half a minute. The first time it
offers to install [Renode](https://renode.io), which simulates the chip (73 MB). On Windows, start it with `.venv\Scripts\python.exe`:

```bash
.venv/bin/python examples/gamepad-two-stick/play.py
```

```text
 10.0 ms  you push the left stick to 30 % of its track (the middle is 50 %)
 10.3 ms    the PC receives X = 82
 11.3 ms    the PC receives X = 77
 20.0 ms  you press A; its contacts bounce for 3 ms
 28.3 ms    the PC receives A pressed
 40.0 ms  the PC asks for full rumble
 42.0 ms    the firmware switches the motor on: up to 230 mA
 42.0 ms    the 5 V rail dips from 4.97 to 4.71 V
 42.3 ms    the PC receives Y = 128, RX = 127, RY = 128
```

The button bounces and still counts once, and the motor pulls the supply down by a quarter of a volt.

To work the gamepad yourself, open it in your browser with [the test bench](docs/bench.md):

```bash
.venv/bin/python -m kicad_mcp.bench examples/gamepad-two-stick/board examples/gamepad-two-stick/firmware/gamepad.elf
```

With Claude, ask for what you want to know: "Does a press of A still count once if the contacts bounce for 3 ms and USB gives only 4.4 V?"

## What is proven, and what isn't

- **No board made with boardman has been built and measured yet.** Every figure here is simulated, and no example board has been ordered.
- **The simulation is tested against calculations,** on Linux and Windows, in [public test runs](https://github.com/ErChoi-com/boardman/actions/workflows/tests.yml).
- **What a schematic doesn't say is a typical figure,** such as the gamepad's motor, USB cable and button contacts.
- **The full simulation is slower than real time.** A second with a motor running takes many minutes. A [quicker one](docs/live-cosim.md) is close, not the same.
- **Known gaps are written down:** [limits](docs/limits.md) and [faults](docs/known-faults.md).

## More

- [Everything it can do, and the usual order of work](docs/using.md)
- [Starting and building firmware, and which chips run](docs/firmware-projects.md)
- [A sensor that has no model yet](docs/register-tables.md), [a whole microcontroller](modelgen/README.md)
- [The cheapest part that does the job](partscore/README.md)
- Example boards: [gamepad](examples/gamepad-two-stick/README.md), [pocket gamepad with Bluetooth](examples/gamepad-pocket/README.md), [NodeX-F407](examples/NodeX-F407/README.md),
  [flight controller](examples/flight-controller/README.md), [FPGA computer](examples/fpga-computer/README.md)
- [More boards](https://github.com/ErChoi-com/boardman/tree/boards) from its tests, most of them other people's designs: what it finished, what not,
  and how Freerouting did
- The code: [MAP.md](MAP.md), [its tests](docs/setup.md#running-the-tests), [what is still to do](docs/todo.md)

## License

MIT, see [LICENSE](LICENSE). The router began as [copper-kicad-mcp](https://github.com/claynicholson/copper-kicad-mcp) by Clay Nicholson, and
the logo import is from [mixelpixx/KiCAD-MCP-Server](https://github.com/mixelpixx/KiCAD-MCP-Server). The simulators are
[ngspice](https://ngspice.sourceforge.io), [Renode](https://github.com/renode/renode), [avr8js](https://github.com/wokwi/avr8js) and
[rp2040js](https://github.com/wokwi/rp2040js); drawing and rule checks are [KiCad](https://www.kicad.org)'s.
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) says exactly what was taken, under which license.

# Your own chips

Write a chip in Verilog, test it, and run real firmware against it on a boardman board, before anything is made.

What this is for: designs of your own, or blocks written from a public manual. Manufacturers don't publish the Verilog of their
chips, so an STM32 or a sensor can't be brought in this way; those are models (`run_firmware`'s own, and `register_tables`).

## The three files

A chip is a folder. `examples/chips/` has two that work:

| Chip | What it does | Shows |
|---|---|---|
| [`btn8`](../examples/chips/btn8/README.md) | eight buttons on three wires, without bounce | the smallest useful chip: SPI, an interrupt, a port of eight pins |
| [`qdec16`](../examples/chips/qdec16/README.md) | counts a rotary encoder | registers to read and write, a filter, flags; firmware for an STM32F072 |

- **The Verilog:** one module is the whole chip and its ports are the pins. Inputs and outputs only, no `inout`.
- **`chip.json`:** what the Verilog doesn't say.

  ```json
  {"part": "QDEC16", "top": "qdec16", "sources": ["qdec16.v"],
   "clock": {"pin": "clk", "hz": 12000000},
   "reset": {"pin": "rst_n", "active": "low"},
   "spi": {"sck": "sck", "mosi": "mosi", "miso": "miso", "cs": "cs_n", "mode": 0, "hz": 1000000}}
  ```

  `reset` and `spi` can be left out. `kicad_mcp/silicon/description.py` lists every field.
- **`test.py`:** functions named `test_...`, each given the chip fresh out of its reset.

  ```python
  def test_counts_up(chip):
      chip.spi([1, 1])              # CS low, the bytes, CS high; returns the bytes that came back
      chip.set("a", 1)              # an input
      chip.run(5)                   # clocks
      assert chip.spi([0x84, 0])[1] == 1
      assert chip.get("irq_n") == 1
  ```

## From an idea to firmware

1. `create(own_chip={'directory': 'chips', 'part': 'MYCHIP1'})` copies an example under the new name. Change it.
2. `check(own_chip={'path': 'chips/mychip1'})` compiles it and runs its tests. A mistake in the Verilog comes back with its file
   and line. A failed test leaves a waveform file in `waves/`, for GTKWave or Surfer. A chip without tests is "not checked".
3. `create(symbol={...})` with the `symbol_pins` that the check returns, and the part number as its name and Value. Then place
   and wire it like any part.
4. `run_firmware(schematic, elf, pins, chips=['chips/mychip1'])`. Inputs nothing on the board drives are set by time:
   `{"at": 0.1, "part": "U2", "set": {"A": 1}}`.

**A chip is a program.** Building one runs a compiler on its Verilog, and using it runs the result on your computer; Verilog can
start other programs. So boardman never builds a chip because it lies in a project's folder, only when `chips` or `path` names
it. Look into a chip you got from someone else before you do.

## What the simulation covers

The chip and the microcontroller share one time. Every change of a pin reaches the chip at the moment the firmware made it, and
every change of an output comes back, however short. The microcontroller waits while SPI moves its bits.

| Covered | Not covered |
|---|---|
| Logic, clock by clock | Delays inside the chip, so whether it is fast enough: that takes synthesis and layout |
| SPI in all four modes; a wrong mode or bit order in the firmware is an error (STM32 except H7) | The firmware's SPI clock rate: the chip sees the `hz` of its `chip.json` |
| The wires: SPI pins crossed on the schematic, or not on the bus, are told and not simulated away | Two parts of your own on one bus both drive MISO on a real board: it needs a tri-state buffer (this is told) |
| Plain pins to and from the microcontroller | Pins to other parts: LEDs, buttons and other chips on the board. Set such inputs with `inputs` |
| A register that starts unknown: it starts random, the same in each run | I2C, UART and `inout` pins |
| `$stop`, `$finish`, failed assertions: errors | Two-level logic only: no `x` or `z` |

- An output is passed on at once when the firmware or a pin made it change, and otherwise within 0.1 ms: a pulse is never lost, but
  its time can be that much late. Don't measure a PWM by it.
- Two changes of its inputs within one clock of the chip: a real one may miss the first. Here the second waits a clock, so nothing
  is missed, and `not_modelled` says that it happened. The simulated processor runs at the speed of the pin file's `sysclk_hz`
  (48 MHz without one on an STM32F0), somewhat faster than a real one, so take it as a hint.
- An input that a resistor on the board holds, on a microcontroller pin that the firmware's pin file doesn't name as an output, stays
  at the resistor's level.
- Files the Verilog reads (`$readmemh`) are looked for from the chip's folder.
- The chip isn't reset with the microcontroller, unless its reset pin is wired to it.
- Only with the microcontrollers Renode runs: not yet beside an ATmega328P or an RP2040, and not on the bench (`bench_open`).

## Setup

Verilator and the GNU C++ compiler, both free.

- **Ubuntu 24.04:** `sudo apt install verilator g++` (Verilator 5.020).
- **Windows:** [MSYS2](https://www.msys2.org), and in its shell `pacman -S mingw-w64-ucrt-x86_64-verilator
  mingw-w64-ucrt-x86_64-gcc`. Then set `VERILATOR` to `C:\msys64\ucrt64\bin`.

The first chip takes some seconds to compile, a change to it about one or two. Builds are kept in `~/.boardman/tools/silicon`; the
folder can be deleted at any time.

## Why not Renode's own link to Verilator

Renode ships one (`plugins/IntegrationLibrary`). It joins a chip to the processor's memory bus (APB, AXI, Wishbone), which is
right for a block inside a microcontroller and has no SPI for a part on a board. It also runs the chip's clock in blocks, a million
cycles unless told otherwise, so pins that move within a block aren't seen in time. boardman uses a small C interface of its own (`kicad_mcp/data/silicon/`) that runs the chip to the exact moment each time something reaches it.

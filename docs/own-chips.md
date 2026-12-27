# Your own chips

Write a chip in Verilog, test it, run real firmware against it on a boardman board, make a checked layout of it, and then the whole
chip as a chip maker takes it, before anything is made.

What this is for: designs of your own, or blocks written from a public manual. Manufacturers don't publish the Verilog of their
chips, so an STM32 or a sensor can't be brought in this way; those are models (`run_firmware`'s own, and `register_tables`).

## The three files

A chip is a folder. `examples/chips/` has three that work:

| Chip | What it does | Shows |
|---|---|---|
| [`btn8`](../examples/chips/btn8/README.md) | eight buttons on three wires, without bounce | the smallest useful chip: SPI, an interrupt, a port of eight pins |
| [`qdec16`](../examples/chips/qdec16/README.md) | counts a rotary encoder | registers to read and write, a filter, flags; firmware for an STM32F072 |
| [`servo4`](../examples/chips/servo4/README.md) | pulses for four servos | no SPI, plain wires, a reset that is active high |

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

5. `check(own_chip={'path': 'chips/mychip1', 'stage': 'layout'})` makes gates and a layout of it: see Layout below.
6. The same with `'stage': 'chip'` makes the whole chip with its pads, as a maker takes it: see The whole chip below.

**A chip is a program.** Building one runs a compiler on its Verilog, and using it runs the result on your computer; Verilog can
start other programs. So boardman never builds a chip because it lies in a project's folder, only when `chips` or `path` names
it. Look into a chip you got from someone else before you do.

## What the simulation covers

The chip and the microcontroller share one time. Every change of a pin reaches the chip at the moment the firmware made it, and
every change of an output comes back, however short. The microcontroller waits while SPI moves its bits.

| Covered | Not covered |
|---|---|
| Logic, clock by clock | Delays inside the chip, so whether it is fast enough: the layout stage says that |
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

## Layout

`stage: 'layout'` runs the chip's tests and then LibreLane, the open source flow, with an open chip kit. The
examples take two to three minutes each. The result says which checks passed, which failed with the number of faults and the
report that lists them, and which gave no result: those are "not checked", and the layout has then not passed.

| Check | Program |
|---|---|
| design rules: widths and distances the factory needs | Magic, and KLayout with the kit's own rules |
| layout against gates: the wires in the layout are the ones that were wanted | Netgen |
| setup and hold time, at the slowest and the fastest corner the kit gives | OpenSTA in OpenROAD |
| its own tests on the gates: the chip's `test.py`, on the gates that were laid out | Yosys, Verilator |
| wiring, overlaps, antenna rules, unconnected pins, power wiring | OpenROAD, Magic |

It also returns the size, the number of cells, the fastest clock, the power, and `above_the_kits_advice`: wires with more load than the
kit's settings recommend, which is no rule of the factory's. The layout (`.gds`), a picture and the gates are put into `layout/` in the chip's
folder.

- **The kit is a choice:** `kit` in `chip.json`, or `kit=` in the call to try the same chip in another. It is any kit that LibreLane knows and that
  is installed; the examples pass every check in `gf180mcuD` (180 nm, 5 V) and `sky130A` (130 nm, 1.8 V). Left out, it is `gf180mcuD`: its 5 V
  logic joins most boards without a level shifter. Cells, corners and rules come from the kit's own files.
- The clock is the `hz` of `chip.json`. Pins are taken to change within a fifth of a clock period of it, LibreLane's default.
- LibreLane's own settings go under `layout` in `chip.json`, for example `"layout": {"FP_CORE_UTIL": 40}` for more room. The result
  repeats them as `own_settings`, since some change what is checked; a check that one of them switches off is "not checked".
- The layout and its files are always this run's: the last ones are deleted first. boardman answers nothing else while it runs.
- **It is a block, not a chip to order.** It has no pads, no protection against static, no seal ring and no package, and how evenly metal
  covers it (density) isn't checked. The next stage has those.
- The tests on the gates have no delays in them. The timing checks cover those.

## The whole chip

`stage: 'chip'` puts the chip between a maker's pads, lays all of it out, checks it as above and then runs the maker's own check on the
finished file. The chip's `test.py` runs on it from pad to pad.

| Maker | What you get | Kits it was tried in | Sizes |
|---|---|---|---|
| `wafer.space` | a chip of your own: pads with protection against static, corners, seal ring, filled metal, ID; bare, or on a plug-in module. 5 V | `gf180mcuD` | `0p5x0p5` (1.94 x 2.53 mm), `0p5x1`, `1x0p5`, `1x1`; tried in the first |
| `Tiny Tapeout` | a tile in a chip that many designs share, on the maker's own test board. 3.3 V in `gf180mcuD`, 1.8 V in `sky130A` | `gf180mcuD`, `sky130A` | their list, `1x1` and up; `1x1` and `1x2` tried |

- **The maker is a choice:** `maker` in `chip.json` or in the call, with a size after it if you like: `wafer.space:0p5x1`. Left out, it is
  `wafer.space` in its smallest size, because that chip goes on a board of your own. The Verilog stays the same for each. To add a maker, add
  an entry to `kicad_mcp/silicon/makers.py`. Sizes and kits come from the maker's own files, so a wrong one is answered with the list.
- **It takes long** (a whole chip of the smallest size one to two hours, most of it design rules; a tile three to six minutes), so it runs on
  by itself: the call answers `running` with the step, and the same call later gives the result. A change to the chip's files or the
  tools stops the old run and starts a new one (its firmware and README don't count); another maker, size or kit is a run of its own beside it. The files are in
  `chip/<kit>-<maker>-<size>/` in the chip's folder; delete that folder to have the same chip made again.
- Settings under `layout` in `chip.json` count here too, but for those the maker holds, such as the size: the result lists them as
  `settings_the_maker_holds`.
- `pads` says which pad each pin went to: inputs first to pads that can only be inputs. The pad of an SPI chip's MISO lets go while CS is
  high, so such a chip can share a bus. Pads without a pin are held low inside.
- **For wafer.space** the result also tells whether the pads and corners make one closed ring (the supply and the protection run through
  it) and whether the seal ring is there. Magic finds the metal of the foundry's own bond pads too wide, which the maker and KLayout's
  rules don't count; the result says so under `accepted`, and any other finding of Magic's fails. For **Tiny Tapeout** the chip's module is named `tt_um_` and your `top`; the maker wants that name to be
  yours alone, so choose `top` accordingly.
- The makers' own files (template, checks) are downloaded once, at a fixed version named in `makers.py`, and run on this computer.
- **boardman submits and orders nothing.** Makers have runs with closing dates, prices and terms: read them on the maker's site.

**On a board.** wafer.space's module plugs into a 70-pin connector. `files.module` in the result has its pins and pads:

```
create(symbol={'project': ..., 'name': 'MYCHIP1', 'pins': files.module})
create(footprint={'project': ..., 'name': 'MYCHIP1_module', 'pads': files.module})
```

`run_firmware(..., chips=[...])` then works with it as with the bare chip. What is soldered is the connector that `solder` names; the module fits
into it both ways round, so mind the mark at pin 1. A Tiny Tapeout tile comes on the maker's board, so there is no part to place.

**What no check here can tell** before real silicon is there: how many of the chips work, how the pads take static and how the outputs
look under a real load, and whether the bonding holds. The simulation has two levels and no temperature or supply noise.

## Setup

Verilator and the GNU C++ compiler, both free.

- **Ubuntu 24.04:** `sudo apt install verilator g++` (Verilator 5.020).
- **Windows:** [MSYS2](https://www.msys2.org), and in its shell `pacman -S mingw-w64-ucrt-x86_64-verilator
  mingw-w64-ucrt-x86_64-gcc`. Then set `VERILATOR` to `C:\msys64\ucrt64\bin`.

For the layout stage, also free (Linux; macOS should work and wasn't tried):

```bash
python3.12 -m venv ~/librelane && ~/librelane/bin/pip install 'librelane[tools]==3.1.1'     # about 0.7 GB
~/librelane/bin/librelane --pdk gf180mcuD --smoke-test                             # gets the chip kit too, about 2 GB
export LIBRELANE=~/librelane/bin                                                  # PDK_ROOT if the kit isn't in ~/.ciel
```

The whole chip also needs KLayout (below), git, and a few Python packages for the maker's own check; the call names what is missing, with the line
that installs it. A maker's check that breaks off is told as "not checked", never as a fault in the chip.

KLayout's own rule check needs the program from [klayout.org](https://www.klayout.org), 0.30 or newer. Ubuntu 24.04 has 0.28, which stops
with an error in this kit's rules. Without it that one check is "not checked", and a whole chip isn't started.
A KLayout built with Ruby 3.3 can break off in these rules with "Heap lost" (seen with 0.30.14). Then point `KLAYOUT` to a script named
`klayout` that runs `/path/to/klayout -rm no_gc.rb "$@"`, with the one line `GC.disable` in `no_gc.rb`.

**On Windows** there are no Windows builds of Magic, Netgen and OpenROAD in LibreLane's packages, so the layout stage works only inside
WSL 2, with boardman set up there as on Linux. That wasn't tried. Everything else on this page runs on Windows itself.

The first chip takes some seconds to compile, a change to it about one or two. Builds are kept in `~/.boardman/tools/silicon`; the
folder can be deleted at any time.

## Why not Renode's own link to Verilator

Renode ships one (`plugins/IntegrationLibrary`). It joins a chip to the processor's memory bus (APB, AXI, Wishbone), which is
right for a block inside a microcontroller and has no SPI for a part on a board. It also runs the chip's clock in blocks, a million
cycles unless told otherwise, so pins that move within a block aren't seen in time. boardman uses a small C interface of its own (`kicad_mcp/data/silicon/`) that runs the chip to the exact moment each time something reaches it.

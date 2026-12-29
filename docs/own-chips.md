# Your own chips

Say what a chip must do, make it from ready blocks or your own Verilog, find out whether its tests are any good, run real firmware against it
on a boardman board, then load it onto an FPGA, or make a checked layout of it and the whole chip as a chip maker takes it, before anything is made.

What this is for: designs of your own, or blocks written from a public manual. Manufacturers don't publish the Verilog of their
chips, so an STM32 or a sensor can't be brought in this way; those are models (`run_firmware`'s own, and `register_tables`).

## From what it must do

First the sentences. They are what the chip is tested against, so settle them with whoever wants the chip, with numbers in them:

```python
create(own_chip={
  "directory": "chips", "part": "PADIO1",
  "must": {"R1": "A button counts as pressed once its pin has been low for 8 ms.",
           "R2": "When the microcontroller has said nothing for 500 ms, no servo gets a pulse until it speaks again."},
  "blocks": {"buttons": {"use": "inputs", "N": 8, "MS": 8},
             "left":    {"use": "encoder"},
             "guard":   {"use": "guard", "MS": 500},
             "servo":   {"use": "servo", "N": 4, "safe": "guard.silent"},
             "queue":   {"use": "events"}}})
```

Without `blocks` the call returns the list of them with their settings:

| Block | |
|---|---|
| `inputs` | buttons and switches without bounce |
| `encoder` | position and clicks of a rotary encoder |
| `servo` | pulses for hobby servos |
| `pwm` | levels for lamps and motors |
| `events` | a queue of what happened, with an interrupt line. One goes in with each clock; of those that wait for that, the lowest number goes first |
| `guard` | notices that the microcontroller has gone silent |

boardman joins them: a bus (SPI), a register for each value and setting, an event number for each thing that happens. It writes the Verilog, `chip.json`,
a C header with a function for each register, a README with the table of registers, and a `test.py` with an empty test for each sentence. The tests are
yours to write, and an empty one isn't a pass. Call it again with other blocks or sentences and it joins the chip anew and keeps your tests. `check` refuses a chip whose
Verilog is of other blocks than its `chip.json` has. The chip has a number made from its list of registers, which firmware can compare with its header's.

- A name under `blocks` is yours; pins and registers get it: `servo_width`, `chip.write("servo_width", 200, 2)`.
- `use` can also be the folder of a block of your own: a chip like any other, whose `chip.json` has a `block` that says what goes where. The ready ones
  in `kicad_mcp/data/silicon/blocks` are such folders. A setting of more than 8 bits reaches the block byte by byte; a value that is read is of one moment.
- What no block does, you write in Verilog: start from an example with `like`.

## Are its tests any good?

A chip can't be changed once it is made, and a test that passes says nothing about what it doesn't look at. So `check` then tests the tests: it plants
200 small faults in the Verilog, one at a time (a wire always 0, always 1 or upside down), and runs `test.py` on each. A fault that no test notices is a
line they say nothing about. Below 95 % noticed, the chip is "partly checked", not passed, and `planted_faults` lists the lines.

| | Finds | Doesn't find |
|---|---|---|
| **Tests with random inputs**, like those of the templates | a wrong answer to an input nobody thought of | that nobody compares some output, or that no random input reaches some state |
| **Planted faults** | what the tests never look at or never reach | that the tests want the wrong thing: they are checked against themselves, not against you |
| **A proof** | any difference between two things, for every input and for all time | that both are wrong in the same way |

- Some faults change nothing that a pin ever shows: a counter's bit that never moves, stuck. Yosys has to prove that, and only then is it left out
  of the count (`change_nothing`). One that isn't proven in time counts as missed. With two clocks, or registers without a reset, fewer can be proven.
- In a counter only stuck bits are planted: with a bit upside down it often only counts in another order, which no pin shows.
- In a chip made of ready blocks the faults go into what joins them, as the blocks have tests of their own that notice 95 % of theirs. Those ran with one
  choice of settings each, not with yours, so test what your settings change.
- `test_r1_...` is about the sentence R1. The result lists each sentence with its tests, and says which has none, and whose tests notice nothing.
- It takes 5 to 80 seconds. After 45 seconds of tests it stops and says how many faults weren't tried; quick tests get further: `chip.run_until_change(n)`
  instead of a loop of single clocks, and whole ports at once, `chip.set("width", 200)`.

## The files

A chip is a folder. `examples/chips/` has four that work:

| Chip | What it does | Shows |
|---|---|---|
| [`padio1`](../examples/chips/padio1/README.md) | 8 buttons, 2 encoders, 4 servos and a queue of events over SPI | a chip made of blocks, with nine sentences and firmware for an STM32F072 |
| [`btn8`](../examples/chips/btn8/README.md) | eight buttons on three wires, without bounce | the smallest useful chip: SPI, an interrupt, a port of eight pins |
| [`qdec16`](../examples/chips/qdec16/README.md) | counts a rotary encoder | registers to read and write, a filter, flags; firmware for an STM32F072 |
| [`servo4`](../examples/chips/servo4/README.md) | pulses for four servos | no SPI, plain wires, a reset that is active high |

- **The Verilog:** one module is the whole chip and its ports are the pins. A pin that works both ways is an `inout`, `assign dq = on ? out : 1'bz;` (on an iCE40 or as a plain chip; fitting one to an ECP5 is refused).
- **`chip.json`:** what the Verilog doesn't say.

  ```json
  {"part": "QDEC16", "top": "qdec16", "sources": ["qdec16.v"],
   "clock": {"pin": "clk", "hz": 12000000},
   "reset": {"pin": "rst_n", "active": "low"},
   "spi": {"sck": "sck", "mosi": "mosi", "miso": "miso", "cs": "cs_n", "mode": 0, "hz": 1000000}}
  ```

  `reset`, `spi`, the sentences under `must` and the settings for [a layout](#layout) and [an FPGA](#on-an-fpga) can be left out. `kicad_mcp/silicon/description.py` lists every field.
- **`test.py`:** functions named `test_...`, each given the chip fresh out of its reset. What must hold stands in an `assert`; a test that
  returns something, or that has a `yield` or is `async`, fails and says so.

  ```python
  def test_counts_up(chip):
      chip.spi([1, 1])              # CS low, the bytes, CS high; returns the bytes that came back
      chip.set("a", 1)              # an input
      chip.run(5)                   # clocks
      assert chip.spi([0x84, 0])[1] == 1
      assert chip.get("irq_n") == 1
      chip.ms(20)                   # milliseconds
      chip.write("servo_width", 200, 2)     # a chip made of blocks: a register by its name, and which of several
  ```

  On an `inout`, `set` is what the board puts there, `get` the level that results, and `chip.drives("dq[0]")` says whether the chip
  drives it. For what happens between the clock's two edges, move the clock yourself: `chip.set("clk", 1)`, look, `chip.set("clk", 0)`.

  Each test runs three times, each time with other values in the registers at power-up, as in a real chip.

## From an idea to firmware

1. `create(own_chip={...})` as above, or with `'like': 'btn8'` in place of blocks: that copies the example under the new name, to rewrite.
2. `check(own_chip={'path': 'chips/mychip1'})` compiles it and runs its tests. A mistake in the Verilog comes back with its file
   and line. A failed test leaves a waveform file in `waves/`, for GTKWave or Surfer. Then it plants faults to test the tests.
3. `create(symbol={...})` with the `symbol_pins` that the check returns, and the part number as its name and Value. Then place
   and wire it like any part.
4. `run_firmware(schematic, elf, pins, chips=['chips/mychip1'])`. Inputs nothing on the board drives are set by time:
   `{"at": 0.1, "part": "U2", "set": {"A": 1}}`.
5. `check(own_chip={'path': 'chips/mychip1', 'stage': 'fpga'})` fits it to an FPGA, to have it in real hardware: see On an FPGA below.
6. With `'stage': 'layout'` it makes gates and a layout of it: see Layout below.
7. With `'stage': 'chip'` it makes the whole chip with its pads, as a maker takes it: see The whole chip below.

**A chip is a program.** Building one runs a compiler on its Verilog, and using it runs the result on your computer; Verilog can
start other programs. So boardman never builds a chip because it lies in a project's folder, only when `chips` or `path` names
it. Look into a chip you got from someone else before you do.

## What the simulation covers

The chip and the microcontroller share one time. Every change of a pin reaches the chip at the moment the firmware made it, and
every change of an output comes back, however short. The microcontroller waits while SPI moves its bits.

| Covered | Not covered |
|---|---|
| Logic, clock by clock | Delays inside the chip, so whether it is fast enough: the layout stage says that |
| SPI in all four modes; a wrong mode or bit order in the firmware is an error (STM32 except H7; elsewhere `not_modelled` says that it isn't compared) | The firmware's SPI clock rate: the chip sees the `hz` of its `chip.json` |
| The wires: SPI pins crossed on the schematic, or not on the bus, are told and not simulated away | Two parts of your own on one bus both drive MISO on a real board: it needs a tri-state buffer, or `miso` as an `inout` that the chip lets go (this is told) |
| Plain pins to and from the microcontroller | Pins to other parts: LEDs, buttons and other chips on the board. Set such inputs with `inputs` |
| A register that starts unknown: it starts random, the same in each run | I2C and UART. What the chip puts on an `inout` other than `miso` doesn't reach the microcontroller (this is told) |
| `$stop`, `$finish`, failed assertions, a wire that is read and that nothing drives: errors | Two-level logic only: no `x` or `z` |

- An output is passed on at once when the firmware or a pin made it change, and otherwise within 0.1 ms: a pulse is never lost, but
  its time can be that much late. Don't measure a PWM by it.
- Two changes of its inputs within one clock of the chip: a real one may miss the first. Here the second waits a clock, so nothing
  is missed, and `not_modelled` says that it happened. The simulated processor runs at the speed of the pin file's `sysclk_hz`
  (48 MHz without one on an STM32F0), somewhat faster than a real one, so take it as a hint.
- An input that a resistor on the board holds, on a microcontroller pin that the firmware's pin file doesn't name as an output, stays
  at the resistor's level.
- Files the Verilog reads (`$readmemh`) are looked for from the chip's folder. End such a file with a line break: without one, Verilator
  5.020 gets its last value wrong.
- The chip isn't reset with the microcontroller, unless its reset pin is wired to it.
- Only with the microcontrollers Renode runs: not yet beside an ATmega328P or an RP2040.

## On an FPGA

An FPGA is a chip that can be loaded with a design, and loaded again with another. `stage: 'fpga'` runs the chip's tests, fits it to the
FPGA that `chip.json` names, and writes the file to load. The examples take a few seconds each. Another FPGA is another name: the Verilog, its
tests and the firmware stay as they are.

| `device` | Family | Size | What it is for |
|---|---|---|---|
| `ICE40UP5K-SG48` (the default) | Lattice iCE40 | 5280 logic cells, 32 pins | small, a package with pads at the edge, boards for about $40 |
| `ICE40HX4K-TQ144` | Lattice iCE40 | 3520 logic cells, 101 pins | faster, more pins, a package with legs |
| `ICE40HX8K-BG121` | Lattice iCE40 | 7680 logic cells, 93 pins | the HX4K's chip, sold whole; a package of 121 balls |
| `LFE5U-85F-6BG381` | Lattice ECP5 | 83640 logic cells, 192 pins | large designs; a package of 381 balls, boards for about $235 |

| Check | How |
|---|---|
| fits the FPGA | Yosys makes logic cells of the Verilog, nextpnr places and wires them |
| clock speed | nextpnr's slowest path between registers, for every clock, against the `hz` of `chip.json` |
| its own tests on the bitstream (iCE40) | the finished file is read back into Verilog, and the chip's `test.py` runs on that |
| its own tests on the wired design (ECP5) | the one program that makes Verilog of an ECP5's file (Project Trellis's `ecp_vlog.py`) leaves RAM blocks out and is in no package, so `test.py` runs on what the file was written from: the cells nextpnr placed and wired. (`ecpunpack` reads the file back as settings, but gives many of the same bits other names than nextpnr does, so comparing the two would need Project Trellis's tables.) The file itself is then "not checked", and the result is "partly checked" at best, not passed |

| Example | Needs | ICE40UP5K | ICE40HX4K | LFE5U-85F, speed grade 6 |
|---|---|---|---|---|
| `btn8` | 1 MHz | 89 cells, 66 MHz | not tried | 141 cells, 196 MHz |
| `qdec16` | 12 MHz | 297 cells, 47 MHz | 297 cells, 134 MHz | 486 cells, 162 MHz |
| `padio1` | 12 MHz | 1004 cells, 33 MHz | not tried | not tried |

(Yosys 0.33 and nextpnr 0.6; other versions give somewhat other numbers.)

- **With firmware:** `run_firmware(schematic, elf, pins, chips=['chips/mychip1/fpga'])` runs what was fitted in place of the Verilog. The part
  on the board can be your chip's own symbol, or KiCad's of the FPGA, such as `FPGA_Lattice:ICE40UP5K-SG48ITR` or `FPGA_Lattice:LFE5U-85F-6BG381x`, wired at the pins the result gives, every unit of it
  placed. If the Verilog, a file it reads or a fitted file has changed since, it is an error, not an old answer. `chips=['chips/mychip1']` runs the Verilog itself; when
  it was what was fitted, `not_modelled` says so. With two FPGAs of one type on a board, give each symbol its design's part number as Value.
- **Which FPGA, which pins:** in `chip.json`, both optional:

  ```json
  "fpga": {"device": "ICE40UP5K-SG48", "pins": {"clk": 35, "miso": 6}}
  ```

  A part with balls has names in place of numbers: `"pins": {"clk": "G2"}`. A pin you don't place gets a free one, always the same one; copy the result's `pins` into `chip.json` once a board is wired, so that a later change of ports can't move them.
- **A design that can't work fails and leaves no file to load:** too large or too many pins (the result says how many it needs and how many there are), a clock
  that is too fast (what it needs and what it reaches), a register the FPGA doesn't have, such as one with both an asynchronous set and an
  asynchronous reset, or one of its own tests.
- **An iCE40's own cells:** `SB_IO` and `SB_LUT4` can be named in the Verilog; boardman has them for the simulation too. Write out all their
  pins (`.CLOCK_ENABLE(1'b1)`, `.D_IN_1()`), and make a port that is read through an `SB_IO` an `inout`: Verilator asks for both. Cells of
  neighbouring pins share `INPUT_CLK`, `OUTPUT_CLK` and `CLOCK_ENABLE`: give all of them the same, used or not, or nextpnr may refuse the pins.
- **Yosys reads somewhat less SystemVerilog than Verilator**, and takes no `$stop`, `$finish`, `assert ... else`, `assert property` or `` `include <file> ``: put what only the simulation needs, but for a plain `assert` or `$display`,
  between `` `ifndef SYNTHESIS `` and `` `endif ``. It finds no `` `include `` in a folder with a space in its name, other than beside the file that asks.

| Covered | Not covered |
|---|---|
| What the finished file does, clock by clock, RAM blocks included; for an ECP5 what the wired design does | Delays in the simulation: speed is a check of its own, from the timing figures of Project IceStorm and Project Trellis, not Lattice's |
| Speed between registers of one clock, those in the pins' own cells included | Signals between two clocks (told as "not checked"), hold times, and the time to and from the pins (in the result's `timing` file) |
| Registers that start at 0 or at their `initial` value, as in the FPGA | The time until it works: a real one loads itself from its flash memory first. By Lattice's figures that takes 140 ms by default, 230 ms for the HX4K and up to 7.7 s for the LFE5U-85F, so let the firmware wait. An iCE40's RAM blocks were [seen to read as 0](https://github.com/cliffordwolf/icotools/issues/2) for about 3 µs more |
| A pin's own cell of the iCE40, `SB_IO`: outputs on both clock edges (DDR), registers in the pin, an output that lets go | Its pull-up and differential inputs: refused |
| RAM and tables written as plain Verilog | The FPGA's own blocks: PLL, internal oscillators, multipliers, the iCE40's large RAM (SPRAM), its hard SPI and I2C, the ECP5's fast serial links. A design that uses one is refused; a `*` is made of logic cells |
| The wires from its pins to the microcontroller | Supplies, the flash memory and the pins that load the FPGA: check those against Lattice's hardware checklist |

- **An output that is `1'bz` some of the time** lets go of its wire then, in the simulation and in the FPGA. One that is always `1'bz` is driven low by
  the FPGA, and nothing tells it: leave such a port out.

**Loading it is yours to do**; boardman writes files only. For an iCE40 the file is `fpga/<name>.fitted.bin`. On a board with an FTDI chip, such as the UPduino
or the iCEBreaker, `iceprog fpga/<name>.fitted.bin` writes it into the board's flash memory (on Windows, the UPduino's
[first steps](https://upduino.readthedocs.io/en/latest/getting_started/first_steps.html) say how to give that chip the driver `iceprog` needs). The iCESugar shows up as a USB drive: copy the file onto it. The board must bring a clock of the
chip's `hz` to its clock pin. The UPduino 3.1 has 12 MHz, as `qdec16` wants, on pin 20 once its jumper `OSC` is closed:
`"pins": {"clk": 20}`. For an ECP5 it is
`fpga/<name>.fitted.bit`. The ULX3S has a version with the LFE5U-85F-6BG381, and brings it 25 MHz on pin G2, where boardman puts a chip's clock;
`openFPGALoader --board=ulx3s fpga/<name>.fitted.bit` loads it until the power goes, and with `--write-flash` for good. An ECP5's pins are set to
3.3 V levels (LVCMOS33), so its banks need 3.3 V.

**Why the iCE40 is the default:** its finished file can be read back and tested itself, KiCad has its symbols and footprints in packages with legs or pads
at the edge, and small boards with it cost about $40.

**Another FPGA** is an entry in `kicad_mcp/silicon/fpga_families.py`: a device of these two families is a few lines, its size, its pins and what
they are for. Another family is one more entry: its programs, the cells that can be simulated, and how its file is written.

## Layout

`stage: 'layout'` runs the chip's tests and then LibreLane, the open source flow, with an open chip kit. The
small examples take two to three minutes each, `padio1` four. The result says which checks passed, which failed with the number of faults and the
report that lists them, and which gave no result: those are "not checked", and the layout has then not passed.

| Check | Program |
|---|---|
| design rules: widths and distances the factory needs | Magic, and KLayout with the kit's own rules |
| layout against gates: the wires in the layout are the ones that were wanted | Netgen |
| setup and hold time, at the slowest and the fastest corner the kit gives | OpenSTA in OpenROAD |
| its own tests on the gates: the chip's `test.py`, on the gates that were laid out | Yosys, Verilator |
| gates equal the Verilog: a proof, for every input and whatever the registers hold; each register's clock, edge and reset are compared too | Yosys |
| wiring, overlaps, antenna rules, unconnected pins, power wiring | OpenROAD, Magic |

It also returns the size, the number of cells, the fastest clock, the power, and `above_the_kits_advice`: wires with more load than the
kit's settings recommend, which is no rule of the factory's. The layout (`.gds`), a picture and the gates are put into `layout/` in the chip's
folder.

- **The kit is a choice:** `kit` in `chip.json`, or `kit=` in the call to try the same chip in another. It is any kit that LibreLane knows and that
  is installed; the examples pass every check in `gf180mcuD` (180 nm, 5 V) and `sky130A` (130 nm, 1.8 V). Left out, it is `gf180mcuD`: its 5 V
  logic joins most boards without a level shifter. Cells, corners and rules come from the kit's own files.
- The clock is the `hz` of `chip.json`. Pins are taken to change within a fifth of a clock period of it, LibreLane's default. If SCK itself clocks
  registers, it is a second clock with the `hz` of `spi`, and signals between the two are "not checked". So are setup and hold time when a register
  runs on any other clock, such as one divided inside the chip: the result names it. For such a chip, write the clocks into a constraint file of your
  own and name it under `layout` (below) as `PNR_SDC_FILE` and `SIGNOFF_SDC_FILE`.
- LibreLane's own settings go under `layout` in `chip.json`, for example `"layout": {"FP_CORE_UTIL": 40}` for more room. The result
  repeats them as `own_settings`, since some change what is checked; a check that one of them switches off is "not checked".
- The layout and its files are always this run's: the last ones are deleted first. boardman answers nothing else while it runs.
- No `inout`: the cells for it belong to the pads, which a block doesn't have.
- **It is a block, not a chip to order.** It has no pads, no protection against static, no seal ring and no package, and how evenly metal
  covers it (density) isn't checked. The next stage has those.
- The proof finds each register of the Verilog among the gates by its name. If the tools renamed or moved one, the result is "not checked" with what is left open:
  not proven isn't different. The same goes for a clock made by logic, for a register with a start value and no reset of the chip's
  own, as a chip has no start values, and for an output that can let go of its wire (`1'bz`). Several clocks are fine. LibreLane itself doesn't compare the two.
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

`run_firmware(..., chips=[...])` then works with it as with the bare chip. What is soldered is the socket that `solder` names; the module fits
into it both ways round, so mind the mark at pin 1. A Tiny Tapeout tile comes on the maker's board, so there is no part to place.

**What no check here can tell** before real silicon is there: how many of the chips work, how the pads take static and how the outputs
look under a real load, and whether the bonding holds. The simulation has two levels and no temperature or supply noise.

## Setup

Verilator and the GNU C++ compiler, and Yosys, which plants the faults and does the proofs. All are free. Without Yosys a chip's tests run, and it is "partly checked".

- **Ubuntu 24.04:** `sudo apt install verilator g++ yosys` (Verilator 5.020, Yosys 0.33).
- **Windows:** [MSYS2](https://www.msys2.org), and in its shell `pacman -S mingw-w64-ucrt-x86_64-verilator
  mingw-w64-ucrt-x86_64-gcc mingw-w64-ucrt-x86_64-yosys`. Then set `VERILATOR` to `C:\msys64\ucrt64\bin`.

For the FPGA stage, also free:

- **Ubuntu 24.04:** `sudo apt install yosys nextpnr-ice40 fpga-icestorm`; for the ECP5 `yosys nextpnr-ecp5 fpga-trellis`.
- **Windows:** in MSYS2's shell, `pacman -S mingw-w64-ucrt-x86_64-yosys mingw-w64-ucrt-x86_64-nextpnr mingw-w64-ucrt-x86_64-icestorm`; for the
  ECP5 `mingw-w64-ucrt-x86_64-prjtrellis` in place of the last. They are found beside Verilator; elsewhere, set `FPGA_TOOLS` to their folder.
- **Newest versions, or macOS (not tried):** unpack [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build) and set `FPGA_TOOLS` to
  its `bin`.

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

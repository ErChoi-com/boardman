# FPGA computer

A 72 x 50 mm, eight-layer computer round an iCE40HX8K (121 balls at 0.8 mm): 32 MB of SDRAM, a TFP410 for HDMI, a USB host port, a microSD
card, audio, 16 MB of configuration flash, and an STM32F072 that brings five supplies up in order and starts the FPGA. 184 parts on both sides, 183 nets.
Made with boardman from a text netlist to JLCPCB's order files. **It has not been built.** Read "Before anyone orders it" first.

| | |
|---|---|
| ![](board-3d-angle.png) | ![](board-3d-bottom.png) |

- `board/`: the KiCad 10 project and its `intent.json` (rails, loads, ratings, what the checks hold it against).
- `design/`: `netlist.py` (every connection), `pins.json` (which ball does what), `intent.json`, and `make.py`, which makes the board from them step by step:
  `PYTHONPATH=../../.. python make.py DIRECTORY schematic place rules route copper finish`. The routing is a search and takes an hour or two.
- `gateware/`: a first design for the FPGA (picture, SDRAM test, registers), its tests, and how to fit it with yosys and nextpnr.
- `firmware/`: the microcontroller's start-up, and its tests on the simulated board.
- `sim/`: the supplies and filters in SPICE; [results.md](sim/results.md).

## Layers

| 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
|---|---|---|---|---|---|---|---|
| signals, parts | ground | signals | 3.3 V | ground, with 1.2 V under the FPGA | signals | ground | signals, parts |

Tracks and gaps of 0.1 mm, vias 0.45/0.2 mm. Six layers were tried first and stayed 22 connections short.

## What was checked

| | Result |
|---|---|
| Wiring rules (ERC), board rules (DRC), board against schematic | no errors, nothing open |
| Pairs | HDMI: 0.16 mm, 100 ohm, 0.04 mm apart in length at most. USB host: 3.5 mm, USB-C at full speed 7 mm. 87 to 93 ohm |
| Buses | SDRAM, video and USB PHY: at most 60 mm long and within 30 mm, 0.2 ns, of each other |
| Supply copper | 1.43 A on 5 V: 0.5 mm; losses at most 2 % at every chip; IPC-2221 widths |
| check_board | ERC, part stress and analog pass; nets that the FPGA, the memories or the card drive can't be judged (no models); 14 remarks on how the drawing looks |
| Microcontroller's firmware in Renode | 13 tests: the start in order, each fault, the FPGA's design going into an empty flash, and a load that breaks off starting nothing |
| FPGA's first design | 14 tests on the Verilog, and the same on what nextpnr fitted |
| Supplies in SPICE | [results.md](sim/results.md) |
| Audit, and a recheck of what was mended | no wrong connection; what is left is below |

## Before anyone orders it

- **From memory, not from a datasheet.** The makers' sites for these could not be reached while this was made: the iCE40HX8K's supply currents, order and
  configuration pins; the SDRAM's timing; the flash's commands; the coils' ratings; the ferrites; JLCPCB's eight-layer stackup, which the 100 and 90 ohm rest on.
  The chip pinouts come from KiCad's library, but for the TPD12S016's, which is TI's.
- **The PLL supplies.** R18 and R19 are 100 ohm. If the FPGA's PLL takes more than about 0.1 mA they have to be 1 ohm.
- **5 V when the USB host port switches on** dips to 4.40 V for about 2 ms with a 0.2 ohm cable; the port's switch and the HDMI switch want 4.5 V.
- **Signal quality is not simulated.** Lengths, impedance and what runs over which plane are; edges, crosstalk and eyes are not, on the HDMI pairs or the SDRAM.
- Which side the audio jack's mouth is on can't be told from its footprint: look at it.
- **Filled and capped vias.** Seven vias under the FPGA cut the edge of a ball's mask opening: order the board with them filled and capped, or solder may run off.
- **How much a USB source must give.** The board takes about 0.85 A at 5 V before anything hangs on its host port. The firmware keeps the port off at a 500 mA
  source, but doesn't throttle the rest.
- **Part numbers.** The BOM has no LCSC numbers: they are picked at the fab. How each part is turned has to be compared with its preview, the USB-C plug above all.
- Small points the audit left open: the USB host pair is 79 ohm by a second formula (12 to 15 mm long, 480 Mbit/s); a powered monitor could feed 3.3 V back through the HDMI chip while the
  board is off; SDRAM's clock enable is held down by 10 kohm during the start, which may be weak; the PLL filters' loops are long (19 mm); a button held at power-up can start the
  microcontroller's own loader on its serial pins.
- The routing was not one run: the router got stuck at two or three open connections and was started again from varied boards until one closed. `make.py` leaves
  whatever is still open to another call of its `route` step.

# NodeX-F407, a motor and sensor controller

A board with a lot on it, drawn, placed, routed and checked by two scripts that call boardman's tools: STM32F407VGT6 with
4 MB of flash, USB-C, CAN, two motors (DRV8833) with an encoder input, four buffered analog inputs and four more on an
ADS1115, 24 free pins on headers, 12 V in with 7.6 V, 5 V and 3.3 V made on the board. 150 parts, 122 nets, 4 layers,
115 x 90 mm.

**It has not been built.** Every check below ran on files and in simulation; nothing was measured on a real board.

![The board from the top](board-3d-top.png)

    python examples/NodeX-F407/build.py          # the schematic, from nothing: about a minute
    python examples/NodeX-F407/pcb.py            # the board and its order files: about 10 minutes

- `build.py` holds the design: each part, each net, and what the board has to stand (`INTENT`). It ends by reading the
  drawn schematic back through KiCad's own netlist and stops if a single pin is on another net than it asked for.
- `pcb.py` makes the board: `setup`, `place`, `route`, `finish`, one at a time if you like. The converters, the motor
  driver and the plugs stand where the script says; boardman places the other 120 or so parts and routes everything.
- `NodeX-F407/` is what they made, to open in KiCad 10. The order files aren't kept here: `pcb.py finish` makes them.

## What was checked
- **Connections:** all 492 pins against the script, three times: in the schematic by KiCad's own netlist, on the board's
  pads, and in the copper of the order files opened again. `tests/test_nodex.py` does it on every change. The files that
  were here before joined 19 nets in 7 groups, and passed every check that only compared the board with its schematic.
- **KiCad:** no error in ERC or DRC, nothing left to route, within JLCPCB's limits for four layers.
- **`check_board`:** design, stress, signals, board and copper pass, at 1.3 A through the motor supply and through each motor
  output alone. Voltages and worst case are partly checked: the CAN and encoder lines hang on parts with no simulation
  model, and stress names 33 resistors and capacitors whose voltage it couldn't work out for the same reason. `analog`
  isn't checked. Its answer as a whole is still "failed", for the way the schematic is drawn: 12 breaks of its rules of
  looks, such as capacitors lying down or far from their pin.
- **Firmware:** a first program from `create_firmware`, run in Renode on this board: it starts, prints on USART3 and blinks
  the LEDs. The flash and the ADS1115 have no model there.
- **Datasheets:** pin numbers, limits and the parts around each chip, where the datasheet could be opened (below).

## Limits
- 10 to 14 V in, and 1.3 A for both motors together: F1 and F2 hold 2 A, and the converters take what is left.
- The two LM2596 were not simulated switching, and the heat was not simulated either: measure both on a first board.
- The datasheets of Q1, the inductors, the ferrite and the big capacitors were not opened: their figures are a shop's.
- 19 capacitors and the crystal miss the placer's own distances, 3 and 5 mm from their pin: nine by under 2 mm; C50, one
  of the motor chip's supply capacitors, by 2.5 mm; the crystal's far pad by 2.8 mm. The other nine, 6 to 20 mm off, are
  mostly those of filters, which the placer takes for a chip's.

## Where the parts come from
Any part with the same figures will do. These are the ones the figures in `INTENT` belong to.

| Part | Figure that decides | Read in |
|---|---|---|
| U11 DRV8833PWP | motor supply 10.8 V at most, 11.8 V breaks it; 10 µF, 2.2 µF and 10 nF beside it | TI SLVSAR1 |
| D4 SMBJ8.5A | clamps at 10.8 V with 4 A: under U11's limit, which is why the motor supply is 7.6 V and not 9 V | ST DS1283 |
| U2, U3 LM2596S | 1.5 V over the output at least, so 10 V in at least; input capacitor for half the load current | TI SNVS124 |
| C4, C6, C7 EEU-FR1V331 | 330 µF, 35 V, 1.33 A of ripple | DigiKey's page |
| L1, L2 SRR1260-330M | 33 µH, saturates at 2.8 A | DigiKey's page |
| U4 TLV1117LV33 | stable with a ceramic at its output; 5.5 V in at most | TI TLV1117LV |
| D5 ESD2CAN24-Q1 | 3 pF a line; drawn with KiCad's NUP2105L, the same pin for pin | TI SLVSFW5 |
| U7 SN65HVD233 | its bus pins stand 36 V, the SN65HVD230's 16 V | TI SLLS557 |
| Y1 CX3225SA08000D0GTWL1 | 8 pF load, 500 Ω at most: the chip starts it with 8 times the gain it needs | Kyocera, ST DS8626 and AN2867 |
| Q1 AO3401A with DZ1 BZT52C8V2 | gate 12 V at most, held at 8.7 V | DigiKey's page |
| F1, F2 | 1812, holds 2 A, 24 V | any maker |
| J4 TYPE-C-31-M-12 | the footprint is this connector's | HRO's drawing |

In the firmware: PA9 sees USB power through a divider, so read it as a plain input and keep the chip's own VBUS sensing off
(ST AN4879, 2.6). /WP of the flash hangs on PD3 with a pull-up.

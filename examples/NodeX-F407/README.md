# NodeX-F407, a motor and sensor controller

A board with a lot on it, drawn, placed, routed and checked by two scripts that call boardman's tools: STM32F407VGT6 with
4 MB of flash, USB-C, CAN, two motors (DRV8833) with an encoder input, four buffered analog inputs and four more on an
ADS1115, 24 free pins on headers, 12 V in with 7.6 V, 5 V and 3.3 V made on the board. 150 parts, 122 nets, 4 layers,
115 x 90 mm.

**It has not been built.** Every check below ran on files and in simulation; nothing was measured on a real board.

![The board from the top](board-3d-top.png)

    python examples/NodeX-F407/build.py          # the schematic, from nothing: about a minute
    python examples/NodeX-F407/pcb.py            # the board and its order files: a few minutes

- `build.py` holds the design: each part, each net, and what the board has to stand (`INTENT`). It ends by reading the
  drawn schematic back through KiCad's own netlist and stops if a single pin is on another net than it asked for.
- `pcb.py` makes the board: `setup`, `place`, `route`, `finish`, one at a time if you like. It holds where each part stands
  and the tracks that were drawn by hand; boardman routes everything else.
- `NodeX-F407/` is the design to open in KiCad 10. The order files aren't kept here: `pcb.py finish` makes them.

## How it was laid out
Laid out anew on 29 December 2026 with boardman's newer placer and router (pull requests 52 to 54). The circuit, the outline, the
plugs' places and the design rules stayed as they were.

- **Not all of it is automatic.** The placer proposed eight layouts and the best was taken. Then some parts were moved by hand:
  the motor driver to its plug, the 5 V converter, the capacitors beside U1 and a few small ones. The main power tracks were drawn
  by hand too: the motor's outputs and supply, the 12 V to the 5 V converter. So were the crystal's.
- **The saved tracks come from one run of that router.** Running `pcb.py` puts every part in the same place, but the router's
  tracks can differ. A run from nothing with that router came out clean as well; with the router from before pull request 53 it
  left two connections open. Look at what it prints before you order what it made.

| Against the layout of 28 December | Then | Now |
|---|---|---|
| Parts further from their pin or plug than the newer placer's rules allow | 29, by 257 mm in all | 3, by 7 mm |
| Track | 3,891 mm | 3,174 mm |
| Vias | 452 | 329 |
| Thinnest track of the motor supply | 0.15 mm, beside poured copper | 0.4 mm at U11's pins, 0.8 mm or more elsewhere |
| **Worse:** switching track of each converter | 10 mm | 19 mm |
| **Worse:** USB data lines, from U1 to their resistors | 43 and 48 mm | 60 and 66 mm |
| **Worse:** analog supply | 92 mm | 142 mm |

![The copper on the front](board-copper-front.png)

Orange is the 12 V input, the motor's supply and the motor's outputs.

## What was checked
- **Connections:** all 492 pins against the script, three times: in the schematic by KiCad's own netlist, on the board's
  pads, and in the copper of the order files opened again. `tests/test_nodex.py` does it on every change. The files that
  were here before joined 19 nets in 7 groups, and passed every check that only compared the board with its schematic.
- **KiCad:** no error in ERC or DRC, nothing left to route, within JLCPCB's limits for four layers.
- **`check_board`:** design, stress, signals, board and copper pass, at 1.3 A through the motor supply and through each motor
  output alone. Its answer as a whole is "partly checked": the CAN and encoder lines hang on parts with no simulation model, so
  voltages and worst case are only partly known, and `analog` isn't checked. Stress names 33 resistors and capacitors whose
  voltage it couldn't work out for the same reason. The drawing breaks 8 of boardman's rules of looks.
- **Firmware:** a first program from `create_firmware`, run in Renode on this board: it starts, prints on USART3 and blinks
  the LEDs. The flash and the ADS1115 have no model there.
- **Datasheets:** pin numbers, limits and the parts around each chip, where the datasheet could be opened (below).

## Limits
- 10 to 14 V in, and 1.3 A for both motors together: F1 and F2 hold 2 A, and the converters take what is left.
- The two LM2596 were not simulated switching, and the heat was not simulated either: measure both on a first board.
- The datasheets of Q1, the inductors, the ferrite and the big capacitors were not opened: their figures are a shop's.
- Three distances miss the newer placer's rules: C6, a big capacitor, stands 9.5 mm from the warm converter U3 and not 12.4;
  C26 (reset) and C40 (a filter) are 5.3 mm from their pins on U1 and not 3.
- The switching tracks are longer than they could be, which can mean more noise. Nothing here checks radiated noise.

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

# Two-stick USB gamepad (practice run 1)

A 160 x 66 mm, 2-layer USB-C gamepad built end to end with boardman: STM32F072C8T6, two
analog thumbsticks with press, D-pad, ABXY, L/R, Select, Start, rumble motor, SWD header.
Symmetric layout: D-pad top left, ABXY top right, both sticks low and toward the middle.
Placed, routed with the built-in router (`route_board`) and
checked with `check_board`.

Parts follow a cheapest-that-works rule (LCSC prices, Dec 2026): STM32F072C8T6 (C80488, 64 KB,
from $1.48) in place of the CBT6 ($2.21), since the firmware is about 4 KB; thumbsticks Alps
RKJXV122400R (C918854, about $0.63), the in-production version of the stick.

- `board/`: KiCad 10 project. DRC 0 errors, 0 unconnected; ERC 0. Four M3 mounting holes
  (3.2 mm, non-plated, 3.5 mm keep-out) sit in the rounded corners. J2, the
  pads for a debug and serial header, is marked do-not-populate.
- `firmware/`: bare-metal USB HID gamepad (10 buttons, hat, X/Y, Rx/Ry, rumble output).
  `sh build.sh` with arm-none-eabi-gcc.
- Property tests (`property_tests` on `board/`), generated from the schematic, pins.json, the
  HID descriptor, the intent and `tw-rule:` lines in `firmware/logic.h`:
  - logic: the firmware's C on a PC against mocked registers (`hal.c`, `logic.c`, `tw_host.c`);
  - embedded: the ELF in Renode, registers read at reset, after setup and at the end;
  - circuit: ngspice over USB 4.4-5.5 V, plug-in, inrush, tolerances, -20 to 70 °C, ESD.
  The firmware is split so both builds share one logic file: flash 4324 bytes (4272 before).
  Plugging into a stiff 5.5 V port used to ring +5V to about 8 V, past the XC6206's 7 V
  maximum, and a 5 V clamp diode alone doesn't hold it at the diode's highest breakdown. R8
  (0.47 Ω 0805, after the fuse) and C11 (100 nF, 50 V, at the regulator's input) damp it: the
  peak is now 5.86 V. With rumble at full, R8 drops about 0.06 V and +5V stays above 4.47 V
  on a 4.75 V host. The motor's winding figures are missing, so its start and flyback checks
  don't run.
- `board-3d-top.png`, `board-3d-angle.png`: renders.

Silkscreen: every reference is 1.0 mm text with a 0.15 mm line (JLCPCB's standard minimum),
nearer its own part than any other, clear of pads and other silk, and inside the board edge.
Two footprints are project copies in `board/gamepad_lib.pretty`: the side switches (SW11,
SW12) with pads trimmed to JLCPCB's hole clearance, and the USB-C receptacle (J1) with its
front outline line removed, since the board edge cuts through it.

Fab files are not kept here; `fab_package` on `board/` makes them. It stops on one item: the
thumbstick footprint (U4, U5) has no datasheet behind it. It is drawn from a generic Alps
RKJXV-style outline, not yet checked against the RKJXV122400R datasheet, and the stick 3D body
is a simple stand-in; check both against the part you buy before ordering.

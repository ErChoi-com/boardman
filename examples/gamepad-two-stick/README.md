# Two-stick USB gamepad (practice run 1)

A 160 x 66 mm, 2-layer USB-C gamepad built end to end with tracewright: STM32F072C8T6, two
analog thumbsticks with press, D-pad, ABXY, L/R, Select, Start, rumble motor, SWD header.
Symmetric layout: D-pad top left, ABXY top right, both sticks low and toward the middle.
Placed, routed with the built-in router (`route_board`, all 92 connections in one call) and
checked with `check_board`.

Parts follow a cheapest-that-works rule (LCSC prices, Dec 2026): STM32F072C8T6 (C80488, 64 KB,
from $1.48) in place of the CBT6 ($2.21), since the firmware is about 4 KB; thumbsticks Alps
RKJXV122400R (C918854, about $0.63), the in-production version of the stick.

- `board/`: KiCad 10 project. DRC 0 errors, 0 unconnected; ERC 0. Four M3 mounting holes
  (3.2 mm, non-plated, 3.5 mm keep-out) sit in the rounded corners. The second USB-C
  footprint, J2, is marked do-not-populate.
- `firmware/`: bare-metal USB HID gamepad (10 buttons, hat, X/Y, Rx/Ry, rumble output).
  `sh build.sh` with arm-none-eabi-gcc.
- Property tests (`property_tests` on `board/`), generated from the schematic, pins.json, the
  HID descriptor, the intent and `tw-rule:` lines in `firmware/logic.h`:
  - logic: the firmware's C on a PC against mocked registers (`hal.c`, `logic.c`, `tw_host.c`);
  - embedded: the ELF in Renode, registers read at reset, after setup and at the end;
  - circuit: ngspice over USB 4.4-5.5 V, plug-in, inrush, tolerances, -20 to 70 °C, ESD.
  The firmware is split so both builds share one logic file: flash 4324 bytes (4272 before).
  Open: plugging into a stiff 5.5 V port rings +5V to about 8 V, past the XC6206's 7 V
  maximum; the motor's winding figures are missing, so its start and flyback checks don't run.
- `board-3d-top.png`, `board-3d-angle.png`: renders.

Not an order package: no fab files here. The thumbstick footprint is drawn from a generic
Alps RKJXV-style outline, not yet checked against the RKJXV122400R datasheet, and the stick 3D
body is a simple stand-in; check both against the part you buy before ordering.

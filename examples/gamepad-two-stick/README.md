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
  `gamepad.elf` is it compiled; `sh build.sh` builds it anew, with arm-none-eabi-gcc (`python3 install.py firmware`).
- Property tests (`property_tests` on `board/`), generated from the schematic, pins.json, the
  HID descriptor, the intent and `tw-rule:` lines in `firmware/logic.h`:
  - logic: the firmware's C on a PC against mocked registers (`hal.c`, `logic.c`, `tw_host.c`);
  - embedded: the ELF in Renode, registers read at reset, after setup and at the end;
  - circuit: ngspice over USB 4.4-5.5 V, plug-in, inrush, tolerances, -20 to 70 °C, ESD.
  The firmware is split so both builds share one logic file: flash 4324 bytes (4272 before).
  Plugging into a stiff 5.5 V port used to ring +5V to about 8 V, past the XC6206's 7 V
  maximum, and a 5 V clamp diode alone doesn't hold it at the diode's highest breakdown. R8
  (0.47 Ω 0805, after the fuse) damps it: the peak is now 5.86 V. (C11, 100 nF at the USB
  clamp U2, is there for static discharges and does nothing for this peak.) With rumble at full, R8 drops about 0.08 V and +5V stays above 4.47 V
  on a 4.75 V host. The motor's winding figures are missing, so its start and flyback checks
  don't run.
- `play.py` plays it: a stick push, a bouncing button press and a rumble request, circuit and firmware together. Add a file name, such
  as `run.svg`, for the picture:

  ![A simulated run of the gamepad: a stick push, a bouncing button press and a rumble request, with the pin voltages, the motor current and what the PC received](../../docs/images/gamepad-run.svg)

  The stick reads 77 of 255, the 30 % it was pushed to. The button bounces, yet the PC gets one press: the firmware waits until the contact
  has been still for 5 ms. The motor pulls the supply down by about a quarter of a volt, and three other stick readings move by one step.
- `board-3d-top.png`, `board-3d-angle.png`: renders. The thumbsticks, the USB socket, the buttons and the motor's wires are simple
  stand-in shapes.
- [build-and-measure.md](build-and-measure.md): what each part was checked against, what to look at before ordering,
  and what to measure on the finished board, with the simulated figure beside each; `predict.py` prints those figures.

Silkscreen: every reference is 1.0 mm text with a 0.15 mm line (JLCPCB's standard minimum),
nearer its own part than any other, clear of pads and other silk, and inside the board edge.
Three footprints are the project's own, in `board/gamepad_lib.pretty`: the thumbstick, the side switches (SW11,
SW12) with pads trimmed to JLCPCB's hole clearance, and the USB-C receptacle (J1) with its
front outline line removed, since the board edge cuts through it.

Fab files are not kept here; `fab_package` on `board/` makes them, with nothing left to waive.
Not ordered yet: three things in [build-and-measure.md](build-and-measure.md) want a person's eye
first, above all the maker's drawing of the thumbstick's holes.

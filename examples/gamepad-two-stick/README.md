# Two-stick USB gamepad (practice run 1)

A 160 x 66 mm, 2-layer USB-C gamepad built end to end with tracewright: STM32F072CBT6, two
analog thumbsticks with press, D-pad, ABXY, L/R, Select, Start, rumble motor, SWD header.
Placed, routed with the built-in router (`route_board`) and checked with `check_board`.

- `board/`: KiCad 10 project. DRC 0 errors, 0 unconnected; ERC 0.
- `firmware/`: bare-metal USB HID gamepad (10 buttons, hat, X/Y, Rx/Ry, rumble output).
  `sh build.sh` with arm-none-eabi-gcc.
- `board-3d-top.png`, `board-3d-angle.png`: renders.

Not an order package: no fab files here. The thumbstick footprint is drawn from a generic
Alps RKJXV-style outline and the stick 3D body is a simple stand-in; check both against the
part you buy before ordering.

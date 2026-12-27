# Flight controller, 36 x 36 mm, both sides populated

A drone flight controller for 4 to 6 cell batteries, made with boardman's own tools from a text netlist: placed on both
sides, routed with the built-in router, checked, and flown in simulation. It has not been built.

- STM32F405 at 168 MHz; two motion sensors (LSM6DSO, ISM330DHCX), each on its own SPI bus; LPS22DF pressure sensor;
  16 MB flash; INA228 battery monitor with a 10 mOhm shunt
- 5 V / 2 A and 10 V / 2 A buck supplies (LMR36520, 10 V needs 4 cells or more), a power switch between USB and battery,
  two 3.3 V regulators, one of them for the motion sensors alone
- USB-C, CAN, receiver (SBUS, with a gate that turns it round), GPS, video, eight motor outputs, LED strip, buzzer
- 158 parts, 142 nets, six layers (JLC06161H-3313), 0.1 mm track and gap, 0.4/0.2 mm vias, 30.5 mm M3 pattern

| Connector | Pins from 1 |
|---|---|
| J2 CAN | +5V, CANH, CANL, GND |
| J3 RC | +5V, GND, receiver in, UART out |
| J4 GPS | +5V, GND, TX, RX, SDA, SCL (TX and RX as the flight controller sees them) |
| J5 TV | +10V, GND, TX, RX, GND, SBUS from the video unit (the same net as J3.3: use one of the two) |
| J6 ESC | battery through JP1, GND, current, telemetry, M1, M2, M3, M4 |
| J7 M5-8 | GND, M5, M6, M7, M8, GND |

Pads: BAT+ and - (no protection against a reversed battery: D1 shorts it), BZ+ and BZ- buzzer, LED / 5V / G LED strip.
JP1 joins J6.1 to the battery (then all the board draws goes through that contact: 1 A at most), JP2 ends the CAN bus.

## Files

- `design/flightcore.net`: what boardman was given (`design_from_netlist`); `board/`: the KiCad 10 project it made
- `firmware/`: bare-metal firmware that reads the sensors, takes SBUS and drives the motors. `sh build.sh` with
  arm-none-eabi-gcc; `cc logic_test.c logic.c -lm` for its decisions on a PC; `python simulate.py` flies it on the
  simulated board. It is a demonstration, not a tuned flight controller: use it with propellers off
- `make/make_board.py`: the calls that place, route and finish the board, in order; `labels.py` writes the words on it
- `board-3d-top.png`, `board-3d-bottom.png`, `board-3d-angle.png`, `layers/`: pictures

Order files are not kept here: `fab_package` on `board/` makes them.

## What was checked (27 December 2026)

| Check | Result |
|---|---|
| ERC, DRC with schematic parity | no errors; three warnings: U10 and J1 differ on purpose from KiCad's library, one silkscreen mark is cut by a pad |
| Connections | all 386 routed, nothing open |
| JLCPCB's limits for six layers | none broken, by boardman's table of 22 December 2026 |
| Power tracks and planes (1.5 A at 5 V and 1 A at 10 V, 1.48 A in all from a 13.2 V battery) | pass; the narrowest battery stretch is 0.14 mm of track and the pour beside it |
| Signal levels, supplies per pin | pass |
| Voltages, tolerances | pass where ngspice has a model; the nets that only the chips themselves drive are not judged |
| Stress | fails on two points, below |
| Drawing style of the schematic | fails: labels over wires and capacitors away from their pins. Looks only |
| Firmware on the simulated board | arms, holds level, answers pitch, roll, yaw and throttle the right way, stops when the receiver goes quiet |

No track crosses an inner plane: both ground planes and the 3.3 V plane are whole. The USB pair is 24 and 28 mm long and not
coupled, which full speed doesn't mind.

## Before anyone orders it

Not built, not measured. In order of weight:

1. **Heat**: U2, U3 (buck supplies) and U5 sit on 36 mm of board. Their datasheet figures are for larger ones. Load it step by step
   and measure.
2. **No reverse-polarity protection**: a battery the wrong way round is shorted by D1.
3. **Six 50 V input capacitors at 25.2 V** (6 cells, full): 50.4 % of their rating where the rule is 50 %, and no ripple current rating
   was found for the output and input capacitors. Their value under voltage is not known either.
4. **L2** (10 V coil) saturates at 2.4 A and U3 may let 2.8 A through in a short circuit.
5. **USB**: a plug-in's overshoot against U4's 6 V limit was not simulated. On USB alone there is only a little power: unplug receiver
   and GPS to load firmware.
6. **Connector contacts** (JST SH, about 1 A) limit what J6.1 can bring in through JP1.
7. **The sensors' directions** follow from the datasheets and the layout, and the simulation goes by the same table: check them with the
   propellers off.
8. **The crystal's** start-up margin is worked out, not measured. It stands 11 mm from L2, middle to middle.
9. **Prices, stock and part numbers**: jlcpcb.com, lcsc.com and the sites of Winbond, JST, Diodes, TDK and Bosch could not be opened from
   where this was made. The figures of those makers' parts were not read at the makers' own sites: check them against the datasheets.
10. **Assembly on both sides** needs JLCPCB's Standard service, and boards this small go on a panel (`panelize`). Vias of 0.4/0.2 mm
    may cost extra. Not confirmed with them.

## How it was made

`python make/make_board.py FOLDER 7` draws, places, routes and finishes a board without a hand in between: the schematic takes
about a minute, the placement three to four, the routing twenty to thirty-five minutes.
The board in this folder was placed and routed by the same tools, though not in one go: the router was mended while it was made, and
its last steps ran again on the same layout. The last run of the script from
scratch joined 385 of 386 connections and left one at the crystal; the step mended after it (a crystal is laid again before the crowd)
closed that one too. A whole run with that step in has not been made: read what the script prints, and `check` the board.

What was decided, not found by a tool: the parts and the netlist, which parts go below, that the battery parts stay together and the
sensors keep 9 mm from the coils, two starting numbers tried and the better one kept (the other left 3 of 386 connections open), the
pours for the supplies, and the pressure sensor's pads, 0.03 mm smaller all round than KiCad's (it leaves 0.13 mm between them, and
JLCPCB wants 0.15).

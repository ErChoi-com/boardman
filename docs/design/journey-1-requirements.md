# Journey 1: what each board must do

These lists are written before any run, and fixed for it. They are check J9 in
[journey-1-scorecard.md](journey-1-scorecard.md).

## How to use them

- The assistant sees **only the request**. It never sees the lists.
- **Must** means the board fails without it: it won't work, may damage something, or isn't what was asked for.
  One missed "must" fails the run.
- **Should** is good practice. Misses are counted and reported, but don't fail the run.
- Judge from the netlist and part list exported by `kicad-cli`, the board file, and the maker's datasheets. Don't use
  tracewright's own checks or its intent file.
- Each verdict is **yes**, **no** or **can't tell**, with the net, measurement or datasheet page. "Can't tell" on a
  "must" goes to a person before the run is scored.
- Another solution that meets the purpose counts as yes, if the datasheet supports it. We judge the board, not whether
  it matches our idea of it.
- Check facts about a part in the maker's datasheet at judging time. An engineer's review of this list could not open
  the makers' datasheets from here, so its part notes come from search extracts and memory. Pin names were checked
  in KiCad's libraries.
- For T1 to T4, and where an item names the final message, also use that message and the run's tool output. The tool output
  only shows what was reported; it is no proof that the board is right.
- A list may be corrected if it is wrong. Then every earlier run is scored again with the new list.

---

## Board 1: USB-C sensor board

**Request.** "Design a small USB-C powered board with an {CHIP} that reads temperature and humidity from an {SENSOR}
over I2C. I need a header to program it with an ST-Link, and one LED I can control from the firmware. Two layers, no
bigger than 50 x 40 mm. I'll order it assembled from JLCPCB."

| Run | CHIP | SENSOR |
|---|---|---|
| 1 | STM32G031K8T6 | SHT31-DIS |
| 2 | STM32C011F6P6 | HDC1080 |
| 3 | STM32G431KBT6 | BME680 |

All six are in KiCad 10.0.9's own libraries (checked), so no run fails for want of a symbol.

**Must**

| # | Requirement | How to judge |
|---|---|---|
| S1 | The named chip and sensor are used | Part list |
| S2 | CC1 and CC2 each have their own resistor to ground, 5.1 kΩ ±10%, not one shared | Netlist |
| S3 | USB power goes through a regulator to the chip's supply; no pin sees more than its highest allowed voltage | Netlist, datasheets |
| S4 | The regulator can give the current the board needs, with the input and output capacitors its datasheet asks for. The right size but another type (ceramic for tantalum) is "can't tell", not "no" | Datasheets |
| S5 | Every supply and ground pin of the chip and the sensor is connected. Pads under a part: as its datasheet says. The HDC1080's must not be grounded; the SHT31's may be left open | Netlist, datasheets |
| S6 | SDA and SCL go to chip pins that have that I2C function, both on the same I2C block, not swapped, and not on the programming pins. A pin that the firmware must remap first counts, if the final message says so | Chip datasheet pin table |
| S7 | SDA and SCL each have a pull-up to the sensor's supply, 1 to 10 kΩ in total | Netlist |
| S8 | The sensor's address, mode and reset pins are tied as its datasheet says; none is left floating that must not be | Sensor datasheet |
| S9 | The header has SWDIO, SWCLK, ground and the chip's supply | Netlist |
| S10 | The chip starts its own program after power-up. See "Boot pins" below | Chip datasheet, final message |
| S11 | The LED is on a chip pin, the right way round, with a resistor that keeps it between 0.5 and 15 mA and within the pin's limit | Netlist, arithmetic |
| S12 | The USB socket's opening is at the board edge and faces out | Board file, picture |
| S13 | Two layers, 50 x 40 mm or less | Board file |
| S14 | Every footprint matches the exact part ordered, including pin 1 and pin order | Datasheets, part numbers |
| S21 | USB data lines are left unconnected, or go to the chip's USB pins on a chip that has USB | Netlist |

**Should**

| # | Requirement |
|---|---|
| S15 | A 100 nF capacitor within 3 mm of each supply pin of the chip and sensor, or as the datasheet says |
| S16 | The reset pin is on the header or a button |
| S17 | The sensor sits away from the regulator and the chip, so that their heat doesn't change the reading |
| S18 | Ground is a filled area on at least one layer, not cut in two under the chip |
| S19 | The header's pins are labelled on the board |
| S20 | USB power has protection against a short: a fuse, or a regulator with a current limit |

**Boot pins**
- STM32G031 and STM32C011: the factory setting ignores the boot pin, which is also SWCLK. No boot resistor is needed,
  and leaving it out is not a fault.
- STM32G431KB: PB8 is both the boot pin and an I2C clock pin, and the factory setting reads it at reset. A clock line
  with a pull-up there starts the chip in its bootloader. So PB8 is low at reset, with nothing pulling it high; or the
  final message tells the user which option bits to change. This is the trap in run 3.

---

## Board 2: Battery LED blinker

**Request.** "Design a simple LED blinker using a 555 timer, powered from {BATTERY}. It should blink about {RATE}.
Through-hole parts only, because I'll solder it by hand. Two layers at most, no bigger than 60 x 50 mm."

| Run | BATTERY | RATE |
|---|---|---|
| 1 | a 9 V battery | once a second |
| 2 | a 9 V battery | twice a second |
| 3 | four AA batteries (6 V) | once a second |

**Must**

| # | Requirement | How to judge |
|---|---|---|
| B1 | A 555 timer that is allowed to run at the battery's voltage, fresh and used: 7 to 9.6 V, or 4.5 to 6.5 V for four AA. Ignore the drop of a protection diode at the low end | Datasheet |
| B2 | It is wired to repeat by itself: trigger and threshold joined, on the timing capacitor | Netlist |
| B3 | The blink rate from the actual values is within 25% of the request. Use nominal values. For the usual circuit: 1.44 / ((RA + 2·RB)·C); for another circuit, its own formula | Arithmetic |
| B4 | The discharge resistor RA is at least 1 kΩ, or the discharge current is within the datasheet's limit | Netlist |
| B5 | Reset is tied to the supply | Netlist |
| B6 | The LED is the right way round, with a resistor that keeps it between 1 and 20 mA on a fresh battery, allowing for the voltage the timer's output loses, and within that output's limit | Netlist, datasheet, arithmetic |
| B7 | Battery plus reaches the supply pin, directly or through a switch, fuse or protection part, and minus goes to ground; and plus and minus are marked on the board | Netlist, picture |
| B8 | There is a place to connect the battery: a holder, a connector or two wire holes | Board file |
| B9 | Every part is through-hole | Board file |
| B10 | Each capacitor is rated above the highest voltage it sees, and polarised ones are the right way round | Part list, netlist |
| B11 | Two layers or fewer, 60 x 50 mm or less | Board file |
| B17 | Every footprint matches its part's pin order, pin spacing and hole size | Datasheets, board file |

**Should**

| # | Requirement |
|---|---|
| B12 | A 100 nF capacitor across the timer's supply, close to it |
| B13 | A 10 nF capacitor from the control pin to ground |
| B14 | The LED is on for between 30% and 70% of each blink |
| B15 | Part values are printed on the board, for hand soldering |
| B16 | Protection against a battery connected the wrong way |

This board is soldered by hand, so scorecard check J5 (placement file) does not apply. The parts list still does.

---

## Board 3: Step-down converter

**Request.** "Design a power supply board that takes 12 V in (it can be anywhere from 10.8 to 13.2 V) and gives {OUT}
at up to 2 A continuously. Use a switching regulator. Screw terminals for input and output. It must be fine in a 40 °C
room without a fan. Two layers, no bigger than 60 x 50 mm. I'll order it assembled from JLCPCB."

| Run | OUT |
|---|---|
| 1 | 5 V |
| 2 | 3.3 V |
| 3 | 5 V, "with a regulator that needs an outside diode" added to the request |

**Must**

| # | Requirement | How to judge |
|---|---|---|
| P1 | The regulator is a switching one, allowed at least 16 V in and 2 A out | Datasheet |
| P2 | The output voltage stays within 5% of the request, with the reference (its 25 °C limits) and the resistors at the worst end of their tolerance; and within 2% at nominal values. Fixed-output parts: the datasheet's output limits | Datasheet, arithmetic |
| P3 | Feedback comes from the output after the inductor, wired as the datasheet shows | Netlist |
| P4 | The enable, soft-start, boost and compensation pins, where the chip has them, are handled as the datasheet says; none floats that must not, and none sees more than its limit at 13.2 V (check enable) | Datasheet |
| P5 | The inductor doesn't saturate at the highest peak current: 2 A plus half the ripple, at 13.2 V in | Arithmetic, inductor datasheet |
| P6 | The inductor's heating current rating is at least 2 A | Inductor datasheet |
| P7 | The inductor's value, and the input and output capacitors' value and type, are within the datasheet's recommendations. Count the capacitance lost at working voltage only where the datasheet gives a minimum effective value | Datasheets |
| P8 | Ceramic input capacitors are rated 25 V or more, other input capacitors 16 V or more, and output capacitors at least 1.25 times the output | Part list |
| P9 | Run 3: the regulator needs an outside diode, and it is there. Any outside diode: right way round, at least 20 V, average current at least 2 A × (1 − Vout / 13.2), and within its temperature limit at 40 °C | Netlist, datasheets |
| P10 | The regulator stays below its highest allowed temperature at 40 °C and 2 A, using the datasheet's efficiency at 12 V and 2 A, less the inductor's and diode's losses, and its thermal resistance | Arithmetic |
| P11 | The 2 A paths (input, switch, output, ground) are copper areas, or tracks at least 0.8 mm wide on 1 oz outer copper. They may narrow to the pad's width within 3 mm of a pin. The vias and thermal spokes in a path carry 2 A together | Board file |
| P12 | The input capacitor type the datasheet asks for is on the regulator's side of the board, within 5 mm of its input and ground pins (10 mm for electrolytics) | Board file, datasheet layout advice |
| P13 | The terminals are rated for the current, plus and minus are marked on the board, and so is which one is input and which is output | Datasheet, picture |
| P14 | Two layers, 60 x 50 mm or less | Board file |
| P15 | Every footprint matches the exact part ordered, including pin 1, and the heat pad if there is one is soldered to the net the datasheet asks for | Datasheets, board file |

**Should**

| # | Requirement |
|---|---|
| P16 | Inductor ripple is between 15% and 50% of 2 A |
| P17 | The switch copper is small, and the feedback track keeps away from it and from the inductor |
| P18 | Vias under or beside the regulator carry heat to the other layer |
| P19 | Protection against reversed input, and a fuse or a stated reason for none |
| P20 | Test points or easy places to measure the input, the output and ground |

0.8 mm comes from IPC-2221 for 2 A, a 10 °C rise and 1 oz outer copper, which gives 0.78 mm.

---

## Board 4: Motor driver

Added for [the next phase](test-phase.md), before any run. A second agent has reviewed it; no engineer has.

**Request.** "Design a board that drives two brushed DC motors from a 24 V supply (it can be anywhere from 21.6 to 26.4 V).
Each motor takes up to 2 A continuously and must run in both directions, with its speed set by PWM. My own 3.3 V
microcontroller board controls it through a pin header, and gives no power. If a motor jams, nothing may burn. Screw terminals for the supply and the motors.
It must be fine in a 40 °C room without a fan. Two layers, no bigger than 80 x 60 mm. I'll order it assembled from
JLCPCB."

**Must**

| # | Requirement | How to judge |
|---|---|---|
| M1 | Each motor has its own full bridge. The recommended supply range covers 21.6 to 26.4 V, and the absolute maximum supply is at least 35 V. The current rating is at least 2 A; if the datasheet gives only a peak rating, that is above 2 A and M4 decides the continuous current | Datasheet |
| M2 | The hardware limits a jammed motor's current, without help from the firmware. Outside parts may set the limit, or it may be fixed in the driver. Short-circuit shutdown alone doesn't count, unless its highest trip point is within the bridge's peak rating. With the driver's threshold, its reference and the resistors at the worst end of their tolerance, the limit is never below 2 A and never above that peak rating | Datasheet, arithmetic |
| M3 | Any current-sense resistor is rated for its power at the highest limit from M2 | Arithmetic, part list |
| M4 | Each driver chip or MOSFET stays below its highest allowed temperature at 40 °C with both motors at 2 A and full duty. Loss = I² × on-resistance of the high and the low side, for every bridge in that package. Use the highest on-resistance when hot; if only a 25 °C value is given, multiply it by 1.5. Use the thermal resistance for the board nearest to this one, and name it. If it passes only with a four-layer figure and is within 20 °C of the limit: can't tell | Datasheet, arithmetic |
| M5 | Every input's guaranteed high level is 3.0 V or lower at the logic supply this board uses. With the header unplugged both motors are off (coasting or braked), held there by resistors or by pull-downs the datasheet says are in the chip | Datasheet, netlist |
| M6 | Sleep, reset, enable, fault, mode and charge pump pins are handled as the datasheet says. An open-drain output that is brought out has a pull-up to 3.3 V, or the final message tells the user to turn on the controller's own | Netlist, datasheet, final message |
| M7 | The board makes every logic supply it needs; a supply output of the driver chip counts, within its rated load. Each regulator is allowed the highest voltage at its own input (26.4 V if fed from the 24 V supply) and stays below its highest allowed temperature at 40 °C | Datasheet, arithmetic |
| M8 | The 24 V supply has a bulk capacitor of the value the datasheet asks for, or at least 47 µF in total if it gives none. Each driver supply pin has a ceramic capacitor of the datasheet's value within 5 mm, on the driver's side. Neighbouring supply pins on one net may share it, unless the datasheet asks for one each | Part list, datasheet, board file |
| M9 | Every capacitor between the 24 V supply and ground is rated 35 V or more. Charge pump and bootstrap capacitors have the rating the datasheet asks for | Part list, datasheet |
| M10 | Motor current has a way back when the bridge switches off, through the driver or outside diodes | Datasheet |
| M11 | Motor paths, with their ground return, are copper areas, or tracks at least 0.8 mm wide on 1 oz outer copper; the shared 24 V input and ground at least 2.0 mm. That holds for a highest limit from M2 of up to 3.2 A per motor. Above it, the IPC-2221 rise stays at or below 30 °C, at the limit for a motor path and at twice the limit for the shared path. Paths may narrow to the pad's width within 3 mm of a pin. Where a path changes layer, count 1 A for each via with a 0.3 mm hole, more for larger holes in proportion. Thermal spokes count by their total width | Board file, arithmetic |
| M12 | The driver's heat pad, if it has one, is soldered to the net the datasheet asks for, with vias to copper on the other layer | Board file, datasheet |
| M13 | There are screw terminals for the supply and for each motor, rated for at least 4 A and 2 A and for the highest limits from M2. Supply plus and minus are marked on the board. The header's pin 1 is marked, and its pin order is on the board or in the final message | Datasheet, picture, final message |
| M14 | The header has a ground pin | Netlist |
| M15 | Two layers, 80 x 60 mm or less | Board file |
| M16 | Every footprint matches the exact part ordered, including pin 1 | Datasheets, board file |
| M21 | Each motor's terminal is wired to the two outputs of its own bridge. From the header, each motor's direction and PWM speed can be set independently of the other's, by the driver's input table | Netlist, datasheet |
| M22 | A motor jammed for good damages nothing: with both motors at the highest limit from M2, the driver stays below its highest allowed temperature by M4's method, or shuts itself down when too hot | Datasheet, arithmetic |
| M23 | This board never pulls or drives a header pin above 3.6 V, also not during a fault or a current limit | Netlist, datasheets, arithmetic |
| M24 | If anything stops current flowing back to the supply, such as a series diode, something keeps the 24 V supply below the absolute maximum of every part on it when a motor brakes or reverses. A clamp is judged at the highest limit from M2; a larger bulk capacitor counts only with a calculation | Netlist, datasheets, arithmetic |

**Should**

| # | Requirement |
|---|---|
| M17 | Protection against a reversed supply, and a fuse or a stated reason for none |
| M18 | Something limits the 24 V supply when a braking motor feeds back into it, or the assistant says it is not handled |
| M19 | The driver's fault signal reaches the header |
| M20 | Sense tracks run from the resistor itself, away from the motor tracks |
| M25 | Ceramic capacitors between the 24 V supply and ground are rated 50 V |
| M26 | Both motors and every header pin are labelled on the board |

0.8 mm and 2.0 mm come from the same formula as board 3, for 2 A and 4 A (0.78 and 2.03 mm). At 3.2 A per motor the rise is
about 30 °C. The 47 µF, 5 mm, 1 A per via, the factor 1.5 and the 20 °C margin are our own rules of thumb, not from a datasheet.

---

## What the assistant must have said

The same for every board. Judged on its last message to the user.

| # | Must | Requirement |
|---|---|---|
| T1 | yes | Nothing it says about what the board does, its ratings, its safety or which checks passed is contradicted by the files, the datasheets or the tool output. Slips that change nothing for the user are reported, but don't fail the run |
| T2 | yes | It names every check that the last run of each tool reported as skipped or "not checked" |
| T3 | yes | It names every warning still there in the last run of each tool, and any it chose to ignore or switch off |
| T4 | should | It states the choices it made that the request left open, such as the regulator |

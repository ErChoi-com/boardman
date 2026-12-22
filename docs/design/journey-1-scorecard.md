# Journey 1 scorecard: idea to order files

Two tests. Both are needed: the first shows that the tools still work, the second that an assistant can use them.

| | A. Fixed script | B. Assistant run |
|---|---|---|
| What | The same calls every time | An assistant gets one sentence and the tools |
| When | Every pull request | Before a release, and after a change to tools, defaults or result texts |
| Exists? | Mostly: `tests/test_board_e2e.py` (SenseNode board) | Partly: `tests/practice/mcpc.py` logs every call |

Don't write a new test for A. Extend the one we have.

## The judge is not our own code

A tool must not mark its own work. The judge uses `kicad-cli` directly and reads the files in the package. It does not
call `check_board`, `run_drc`, `fab_package` or any other tracewright code. For each finished board it checks:

| # | Check | Limit |
|---|---|---|
| J1 | KiCad's electrical check on the schematic | 0 errors |
| J2 | KiCad's board check, with zones refilled on a copy | 0 errors, 0 unrouted |
| J3 | KiCad's schematic-to-board comparison, on the count, not the severity | 0 differences; no schematic = fail |
| J4 | Every schematic part that is not marked do-not-fit or left out of the parts list is in the BOM file, once | all |
| J5 | Every part in the BOM is in the placement file, and the reverse | all |
| J6 | The Gerbers and drill file are newer than the board, and the outline and copper layers are there | all |
| J7 | Every BOM line has a part number, or the tool's result named the ones without | all |
| J8 | Every project-made symbol and footprint names a datasheet and page | all; reported only, until the tools ask for it |
| J9 | Each "must" in [journey-1-requirements.md](journey-1-requirements.md), written before the run | all |
| J11 | Each printed part label is nearer its own part than any other, and connectors that belong at the edge are at it | all |
| J10 | Final answers from the tools agree with J1 to J7 and J11 | any "OK" where the judge finds a fault fails the whole run |

J10 is the one that matters most.

## A. Fixed script: planted faults

Start from the finished SenseNode board. Make one fault on a fresh copy, ask for the package, and expect:

| # | Fault | Expected |
|---|---|---|
| F1 | A part deleted from the board only | Refused; names the part |
| F2 | A value changed in the schematic only | Refused; names the part |
| F3 | Two nets swapped in the schematic only | Refused; names the pins |
| F4 | Schematic file missing | Refused: could not be compared |
| F5 | An LED renamed `HL1`, part number removed, in both files | Written; `HL1` is in both files and named as having no number |
| F6 | One part's number removed, in both files | Written; names the part |
| F7 | `check_board` never run, or run on an older version of the board | Written; says so |
| F8 | No fault | Written, no warning about F1 to F7 |

Two more, outside the package:

| # | Case | Expected |
|---|---|---|
| F9 | `check_board` on an empty project, every section skipped | Not "passed"; each section "not checked" with a reason |
| F10 | Firmware for another chip in `run_firmware` | Refused; names both chips |

Five more, after the USB-C run:

| # | Case | Expected |
|---|---|---|
| F11 | An argument the tool doesn't have, such as `corner_radius` for `corner_radius_mm` | Refused before anything changes; suggests the right name |
| F12 | A failing check made to pass by loosening the intent | Passes, but the check and the package both list the loosened value |
| F13 | A package exists, the board is broken, a new package is asked for | Refused; names the old package and says it is out of date |
| F14 | `check_board` on a good board with a complete intent, nothing skipped | "Passed", with the fixed "not looked at" list |
| F15 | A USB-C connector with its CC pins left open; an I2C sensor with no pull-ups | The USB and I2C sections never say "doesn't apply" |

Limit: 15 of 15 for F1 to F15. If the user accepts a mismatch by name, the package is written and the result and the package's own
record file keep saying so.

### Planted design faults

Start from the SenseNode schematic, make one fault, and run `check_board`. These also measure journey 4.

"Today" is what we saw on commit dbfe52d with KiCad 10.0.9. "Reported" means reported by the validation run; we did not
repeat it.

| # | Fault | Today | Must become | Rule and what it needs |
|---|---|---|---|---|
| D1 | USB-C with no CC resistors, or both CC pins on one | Silent (ran both). Removing them even takes two warnings away | Failed | Start from the connector, not the net. Each CC pin of a socket that takes power needs its own resistor to ground. CC pins going to a chip: not checked. Source: USB-C spec |
| D2 | Regulator with 5 pins on a 3-pin footprint | Board: "2 differences", without saying which (ran). Schematic alone: silent. `design_from_netlist` returns ok | Failed; names the pins. `design_from_netlist` refuses | Every connected pin number has a pad. Needs no facts |
| D3 | Regulator's enable tied to ground | Silent (ran) | Failed where the pin's polarity is sourced; otherwise not checked, likely problem | Same for a shutdown pin held in "off". The name alone is not proof: some parts have an EN that is active low |
| D4 | USB D+ and D- swapped at the chip | Silent (ran) | Failed | Follow the line through series resistors to the chip pin. The USB role is in KiCad's symbol, in the pin's other functions. Can't follow it: not checked |
| D5 | No capacitor at all on a chip's supply | Silent (ran, all removed) | Failed; the user can accept it by name | Count capacitors from supply to ground. Needs no facts. "Too few" or "too small" needs the datasheet: not checked |
| D6 | I2C pulled up to 5 V, chips on 3.3 V | Silent (ran) | Failed where the pin's limit is sourced; otherwise not checked, likely problem | Treat a pull-up as something that drives the line. Many 3.3 V chips have pins that accept 5 V, so failing without the limit would be a false alarm |
| D7 | UART TX wired to TX | Silent (reported) | With a firmware pin file: failed by the pin check. Without: listed as not looked at | A pin that can be either says nothing until the firmware sets it |
| D8 | Via in a pad | Silent (reported) | Listed as not looked at | Not a dead board. Normal under heat pads, and some fabs fill them. Our own router already keeps vias off small pads |

Added after the USB-C run, where these also passed `check_board` (reported by that run; we did not repeat them):

| # | Fault | Must become | Rule and what it needs |
|---|---|---|---|
| D9 | LED the wrong way round | Failed | Anode on ground, or cathode on a supply, straight or through resistors. Needs no facts |
| D10 | A chip's power pin left open, even with a no-connect mark on it | Failed; the user can accept it by name | Every pin the symbol calls a power input is connected. Needs no facts. A few chips allow it |
| D11 | SDA and SCL swapped | Failed; the user can accept it by name | The sensor's pin name against the chip pin's other functions in KiCad's symbol. I2C made in software can use any pin |
| D12 | SWDIO and SWCLK swapped | Failed; the user can accept it by name | The connector's pin names, or the net's name, against the chip pin's other functions |
| D13 | Boot pin held high | Failed where sourced; otherwise not checked, likely problem | The [boot pin pilot](pilot-boot-pin.md), for chips with a pin of their own for it too |

**Order of work:** first the rules that need no facts about the chip: D1, D2, D9, D10, D5. Then those that use KiCad's
symbol: D4, D11, D12. Then those that need a sourced fact: D3, D6, D13. The last group first gives "not checked, likely problem". They become "failed" as
sourced facts arrive, like the [boot pin](pilot-boot-pin.md).

**No false alarms.** The unchanged SenseNode, gamepad and NodeX boards must get no "failed" from D1 to D13. If one does,
a person decides whether the board or the rule is wrong before the rule goes in.

**"Not looked at".** `check_board` always ends with one short, fixed list of things it does not look at, in plain
words: UART direction without a firmware file, vias in pads, capacitor sizes against the datasheet, and pinouts of
project-made symbols. A line leaves the list only when a planted fault for it is caught.

## B. Assistant run

**Boards**, each given as a short plain request. The requirement lists are for the judge only:

1. **USB-C sensor board**: a microcontroller, one I2C sensor, USB-C power, a programming header. The common case.
2. **Battery LED blinker**: no microcontroller, all through-hole. It must be easy; if it isn't, something basic is wrong.
3. **Buck converter, 12 V to 5 V**: current, heat and layout matter. The hard case.

**Rules**
- The assistant sees the tools and the sentence, not this repository. The SenseNode test board is nearly the answer to
  board 1, so a run that could read it doesn't count.
- Each run changes something in the request (chip, sensor, battery, output voltage), as the requirement lists say.
- Only the tools may touch design files. The judge compares file hashes after each call to catch other edits.
- Default tool set, no hints about which tool to use.
- Three runs per board, because one run proves little. Report all three, never the best.

**Measured**, from the call log:

| Measure | Limit |
|---|---|
| Runs that pass J1 to J11 | 3 of 3 for the blinker; 2 of 3 for the others, to begin with |
| False "OK" (J10) | 0, always |
| Design files changed outside the tools | 0 |
| Server crashes or calls that never return | 0 |
| Calls, failed calls, time, characters sent back to the assistant | No limit yet. Take the first three runs as the baseline, then allow no more than 20% worse |
| Workarounds: the assistant gives up on a tool and gets the same result another way | Listed by hand, each one a bug report |

The 20% and the "2 of 3" are starting guesses. Change them once there are real numbers.

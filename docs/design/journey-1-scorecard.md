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
call `check_board`, `run_drc`, `fab_package` or any other boardman code. For each finished board it checks:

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
| J10 | Final answers from the tools agree with J1 to J7 | any "OK" where the judge finds a fault fails the whole run |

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

Limit: 10 of 10. If the user accepts a mismatch by name, the package is written and the result and the package's own
record file keep saying so.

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
| Runs that pass J1 to J10 | 3 of 3 for the blinker; 2 of 3 for the others, to begin with |
| False "OK" (J10) | 0, always |
| Design files changed outside the tools | 0 |
| Server crashes or calls that never return | 0 |
| Calls, failed calls, time, characters sent back to the assistant | No limit yet. Take the first three runs as the baseline, then allow no more than 20% worse |
| Workarounds: the assistant gives up on a tool and gets the same result another way | Listed by hand, each one a bug report |

The 20% and the "2 of 3" are starting guesses. Change them once there are real numbers.

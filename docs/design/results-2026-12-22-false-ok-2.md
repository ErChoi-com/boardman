# Second test of the false-OK fixes

Tested `bugfix-false-ok` at 2c81acd (draft PR 21) with KiCad 10.0.9, on the same SenseNode board as the
[first test](results-2026-12-22-false-ok.md) and on the gamepad (`waive=['unsourced']`).

**The four faults from the first test are fixed. Don't merge it alone: F15 fails**, and its fix is on another branch.

| Case | SenseNode | Gamepad |
|---|---|---|
| F1 to F4: board and schematic differ, or no schematic | Refused, with the right reason | Refused, with the right reason |
| F5 `HL1`, F6 number removed | In both files, and named | In both files, and named |
| F7 `check_board` never run | Written; "has not been run on this board" | Same |
| F7 board changed after `check_board` | Written; "last ran on another version", names the board file | Same |
| F7 `check_board` ran on this version and failed | Written; says failed and names three problems | Written; says failed, **but the note leaves out the problems** |
| F8 no fault | Written, only the true "not run" note | Same |
| F9 all skipped, empty project | | Not checked, each "you asked to skip it" |
| F13 old package after a refusal | Refused; names the three files; note put beside them | Same |
| F14 good board reaches "passed" | **Not yet**: only the drawing fails (11 crossings, 6 text overlaps) | Not possible yet, see below |
| F15 no "doesn't apply" for a real fault | **Fails**, see below | |

Three connected resistors with no board now give "partly checked", `passed` None, and one clear sentence. Voltages and
signals are "not checked" there, in `check_board` and as tools of their own.

F10 to F12 were not run. The full test suite was not run by us.

## Must be fixed before merging

1. **F15.** Neither section says "doesn't apply", but both say something worse. USB-C with open CC pins: design is
   "passed", with no warning. I2C without pull-ups and with no `i2c` in the intent: design is "passed", with no warning. (With `i2c`
   in the intent it is "partly checked" and says why.) Neither fault is on the "not looked at" list.
2. **The package note hides failures.** When `check_board` failed and also left something unchecked, the note says
   "check_board: failed. Only partly checked: …" and not what failed. The problems must come first (`fab.py:438`).

## Not blocking

- **F14** waits for the drawing work. It must pass once both are merged. The limits must not be loosened to get there.
- **Gamepad.** Two things stop "passed" that the user can't settle. An analog input named in the intent counts as driven
  by the chip; it should count as an input. And there is no way to say that the chip has its own USB pull-up.
- **Stress says "passed" while its warnings say "not checked"** for 10 parts on SenseNode. Accepted for now, because the
  "not looked at" list says so. Better: on a board where nothing makes a voltage above its highest supply, judge those parts
  at that supply. That should settle most of them without a model of the chip.

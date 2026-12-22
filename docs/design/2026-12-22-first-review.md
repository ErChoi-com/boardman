# First review: where the project stands

Tested on commit dbfe52d (PR 18's branch) with KiCad 10.0.9 and Renode 1.17.0. "Ran" means we ran it.
"Read" means we only read the code. An independent reviewer repeated the "ran" items. The journeys are in
[journeys.md](journeys.md).

## In short

The checks are broad and many are good. The weak point is what happens at the end: the tools can hand over an order
package that does not match the schematic and call it OK. Fix that before adding anything.

## Journey 1: idea to order files. Works, but the last step can't be trusted

All on the gamepad example, ran. Each call had `waive=['unsourced']`, because the example's thumbstick footprint
has no datasheet and blocks the package otherwise. Nothing else was waived.

| What we did | What `fab_package` said |
|---|---|
| Deleted capacitor C11 from the board; the schematic still has it | `ok: true`, package written, no hint |
| Changed a resistor's value in the schematic only | `ok: true`, no hint |
| Swapped two button connections in the schematic only | `ok: true`, no hint |
| Deleted the schematic file | `ok: true`; the electrical check was silently left out |
| Removed every part number | `ok: true`, with a note listing them |
| Named an LED `HL1`, with no part number | `ok: true`; the LED is missing from the parts list and the placement file, with no word |

- The mismatch count already exists: `run_drc` returns it as `schematic_parity`, and `check_board` fails on it.
  `fab_package` ignores it. The differences are only warnings to KiCad, so the count must be used, not the errors.
- `run_drc` returns `schematic_parity: 0` when there is no schematic at all. That has to become "not compared".
- `fab_package` neither runs `check_board` nor says that it was not run.
- `HL1` is lost because any reference starting with H is taken for a mounting hole.

Also ran: a made-up three-pin regulator symbol, with no datasheet and with some other part's order number, went
through the library check and KiCad's electrical check with no findings. `check_board` said nothing about the symbol
or the number. Project footprints must name a datasheet; project symbols need not. An assistant that invents a pinout
is the most likely way for this product to produce a dead board.

## Journey 2: change an existing board. Not safe yet

The storage faults (failed saves reported as success, writes that can destroy a schematic, batches that don't fully
undo) were found and reproduced by the supervising session. We did not repeat them. They break this journey outright.

## Journey 3: firmware first. A good start on few chips, and it misses the basic mistakes

- Ran: firmware built for an STM32F072, on the STM32F407 example board. Result: `errors: []`, no text, no hint.
- Ran: firmware that writes to an address where the chip has nothing. Result: `errors: []`. Renode does report it,
  but `run_firmware` turns Renode's warnings off (`RENODE_LOG_LEVEL = 3`).
- Turning all warnings on is not the answer: the good gamepad firmware gives 234 of them. The useful ones are
  accesses to addresses with nothing there and no name; the rest should be summed up per block of the chip.
- Ran: `check_firmware_pins` passes a pin file with no pins and no chip in it.
- Good: with the gamepad, `run_firmware` runs the real firmware and says plainly that USB is not simulated. The USB
  branch is closing that gap.
- Chips: 12 chip files, STM32 and nRF52840 only. No ESP32, RP2040, AVR or SAMD.
- **The chip generator does not reach the user.** No tool reads its chip models, and none lets a user supply one
  (read). It is about 3,400 lines and 38 of the project's 138 commits. Its own report says the STM32G431 and
  STM32C011 already load, with pins, timer and serial port working.
- Adding the STM32G0, which Renode ships, takes more than one line. It ran with one line added, but its clock was
  wrong (11 ticks for 10) and voltage inputs were refused.

## Journey 4: look over my board. Strong checks, unclear answer

- `check_board` counts "skipped" and "nothing to check" as passed. Ran: an empty project with every section skipped
  gives `passed: true`.
- Without an intent file, the gamepad fails with 7 demands for data (loads, the regulator's and diode's ratings).
  Its worst-case and analog sections say `passed: true` although nothing was judged.
- So the top-level answer mixes "your board is wrong" with "I don't know this part". A user can't tell which.
- Ran: `check_board` on the gamepad took 196 s, with three other checks running beside it.

## The four design ideas

**(a) One storage layer; one door to pcbnew. Yes to the first, now. Not yet to the second.**
KiCad's own Python package says the old module is removed in KiCad 11, so the door is right in the end. But 32 of our
modules use pcbnew, in about 560 places. Moving them all changes nothing for a user of KiCad 10. Keep the two jobs apart. Do
storage first: write to a temporary file, check it, swap it in, and raise an error on any failure. Move pcbnew calls
only in files being changed anyway, and stop new ones. The published package (0.9.3) says it needs KiCad running, so
the replacement may not fit a server with no window. Test that on a KiCad 11 preview before designing the door
around it. We could not read KiCad's site from here.

**(b) One sourced description per chip. Yes to the rule, no to a big format up front.**
"Each value has a source or is marked unknown" is right. But the plan feeds only the simulators. The same facts (pin
names, highest supply, highest current) are what journeys 1 and 4 lack today: that is where dead boards come from.
Start with one chip, and two users of the data: the schematic check and the simulator. Let the format grow from
those. An "unknown" must show up in the user's result, or it is no use.

**(c) One simulator interface. Agree on the result first, not the interface.**
Every simulator should return the same answer: what ran, what the firmware used that is not there, wrong chip or not.
Take the interface from two that work (Renode and the AVR one). Don't design for a third.

**(d) About 125 tools, switched on when needed. The switch exists; the default is wrong.**
Ran: by default all 125 load, about 134,000 characters before the user has said a word. The `design` set is 37 tools
and 23,500 characters, and `enable_tools` loads more. Make `design` the default. First add what the journeys need and
it lacks: `run_firmware`, the firmware pin check, the Renode export, creating symbols and footprints, setting a part's
fields, and `get_netlist`. Then check that journey 1 finishes at least as well as with everything loaded.
Clients that ignore a changed tool list need a documented way to load all. Some checks sit outside the `check` tool
(`check_analog`, `check_impedance`), so the naming rule is not kept.

## What to do next, in order

1. **No false OK.** `fab_package` refuses when board and schematic differ or could not be compared, never drops a
   part silently, and says whether `check_board` ran on this exact board. All checks get the three answers.
   `run_firmware` refuses firmware for another chip and reports use of missing hardware. Each case above becomes a
   test. Small changes, biggest gain.
2. **Safe saving**, as in (a), without the pcbnew move.
3. **Journey 1 as a standing test**, with the scorecard from journeys.md. The USB-C sensor run is its first result.
   It needs working CI, so the 19 failing tests come first here.
4. **Bring the existing simulation work to the user.** Merge USB. Let `run_firmware` take a generated chip model and
   ship two or three that boot, each with a list of what is missing.
5. **Know the part.** A project symbol must cite its datasheet pages, as footprints do. Ratings are kept with the
   part, so the user is not asked twice. Order numbers are compared with the part, or marked "not compared".

## Stop, or put off

- **Interrupt score in the chip generator: finish the strict version, then stop.** The old score can't see two swapped
  interrupt lines, and firmware on such a model hangs with no reason given. After that, count what a user sees:
  firmware that boots and reference tests that pass (196 of 373 at the last count).
- **Full chip description format:** put off until one chip has gone through, as in (b).
- **Moving all of pcbnew:** put off.
- **RP2040:** after USB and AVR are merged. The user asked for AVR and it already runs, so it gets finished.
- **Drawing quality:** go on only with faults that journey 1 or a real board shows. Manufacturability stays.
- **New tools and new check kinds:** none until 1 to 3 are done.

## Questions for the user

1. Which chips will your next boards use? That sets the order of the simulator work.
2. When something could not be checked, should the order package be refused until you accept it by name, or written
   with a clear warning? We suggest: refuse for a mismatch, warn for "not checked".
3. Is it fine to support only KiCad 10 for now?

## What we did not check

- The storage faults, and the 19 failing CI tests (taken from the supervising session).
- What users of similar tools complain about: the pages could not be opened, so we do not rely on them.
- macOS and Windows. `open_in_kicad` starts `.exe` files on every system: it fails on Linux (ran), and by reading on
  macOS too.

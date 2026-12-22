# Third test of the false-OK fixes

Tested `bugfix-false-ok` at 9460274, its final commit (PR 21), with KiCad 10.0.9 on SenseNode and the gamepad. Before
this: [first](results-2026-12-22-false-ok.md), [second](results-2026-12-22-false-ok-2.md).

**This branch is good to go into the combined merge. It must not go in alone: F15 still fails, as expected.**

| Case | Result |
|---|---|
| F1 to F6, F8, F9, F13 | Pass, on both boards where they apply |
| F7, `check_board` never run; run and failed | Pass on both. The package note now names what failed, then what was not checked |
| F7, board changed after `check_board` | Pass on SenseNode; not repeated on the gamepad |
| New: part number changed in the schematic only, and the project ignores such differences | Refused on both; names the part and both numbers |
| Units in the intent, 37 values | "3M" and "3m" for a 3.3 V supply, wrong units, "nan", empty and 1e30 are refused, naming the entry. "3.3V", "80mA", "8MHz", "20pF", "150C" are read right |
| Three resistors, nothing to judge | "Partly checked"; voltages and signals "not checked" |
| F14, a good board reaches "passed" | **Pass, together with `kicad-polish` at c25e264** (our own trial merge, no conflicts). A freshly built SenseNode: 9 sections passed, analog doesn't apply, no wire crossings, package written |
| F15, open CC pins; I2C without pull-ups | **Fails:** design still "passed", no warning. The fix is on the main session's branch |

Not run by us: the full test suite, Windows, F10 to F12. The GitHub test run on this commit had not finished.

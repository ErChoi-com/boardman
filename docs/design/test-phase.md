# Next phase: full boards, customization, stress and edge cases

A plan, for after the combined merge. Everything runs on one named commit. Nothing is ever ordered or uploaded.

**One rule for every test.** It passes if the tool did what was asked and something other than our code confirms it, or if it refused
with a clear reason and the files are byte for byte the same. A crash, silence, or "done" when it wasn't is a failure.

## 1. The outside check of a package

Build this first; every board needs it. It uses nothing from `kicad_mcp`.

| # | Check | With |
|---|---|---|
| P1 | All layers there; board size and number of holes right | The Gerber reader `gerbonara`, against KiCad's own statistics |
| P2 | The copper in the files joins the right pads and no others | Copper shapes from the Gerbers, against KiCad's IPC-D-356 net list |
| P3 | Same result as a fresh export | `kicad-cli` on a copy of the board. Finds old files, not faults in KiCad's own export |
| P4 | Every part, value and part number is in the parts list, once | `kicad-cli sch export bom` |
| P5 | Position, side and rotation | `kicad-cli pcb export pos`. For diodes, LEDs, chips and connectors a person compares pin 1 with the datasheet. No datasheet: "not checked" |
| P6 | One picture of each side, looked at | Drawn from the Gerbers |

**It must first catch six planted faults:** a missing layer, holes moved 1 mm, an unfilled ground area, a missing parts-list line,
two swapped positions, a diode turned round. Until it does, no pass counts.

Tried on the SenseNode package: `gerbonara` read all 9 layers, the size (40 x 30 mm) and 51 holes. It did not tell
plated holes from plain ones, so take that from the drill file names.

## 2. Ten boards, from an empty folder to a package

All are journey 1; the table names what else each covers. Each one has a planted fault the tools must catch.

| # | Board | What it adds | A person checks before paying | Planted fault |
|---|---|---|---|---|
| 1 | ATmega328P data logger, through-hole and surface-mount | Journey 3: AVR firmware | Reset and programming header | Two header pins swapped |
| 2 | 4-layer STM32 board, USB, several sheets | Impedance, inner planes | Stackup matches the fab's; USB pair unbroken | USB pair over a gap in the plane |
| 3 | Step-down converter, 12 V to 5 V, 2 A | Heat, wide copper; [requirements exist](journey-1-requirements.md) | Input loop small; coil and diode ratings | Feedback resistor ten times too big |
| 4 | Motor driver, 24 V, 2 A per motor | Heat pads, rule for power tracks; [requirements](journey-1-requirements.md) | Current path widths; supply capacitor voltage | One power track 0.2 mm wide |
| 5 | Battery board with USB-C charger, 20 x 15 mm | Very small, parts on both sides | Battery polarity; charge current | Battery connector reversed |
| 6 | Sensor amplifier with ADC and reference | Analog checks | Input range; quiet ground | Amplifier inputs swapped |
| 7 | Radio module board | Keep-out under the antenna | Antenna over the edge, no copper near it | Ground copper under the antenna |
| 8 | 16-channel relay board, 300 x 200 mm | Very large, repeated sheets, mains spacing | Spacing between mains and low voltage | Spacing cut to 1 mm |
| 9 | Panel of ten of board 5 | Panel, tabs, rails | Breaks apart; parts clear of tabs | A part over a break line |
| 10 | Round 555 blinker with a logo | Odd shape, all by hand; requirements exist | Holes fit the parts | LED reversed |

Judge each with [the scorecard](journey-1-scorecard.md) and P1 to P6. Journey 2: change one part on a finished board, on 2,
4 and 5. Journey 4: give 3 and 6 to a fresh assistant as someone else's board.

**Expected gap:** the fab limits on record are for 2 layers only. For board 2 the package must say "not checked". We tried to look up the 4-layer limits on 22
December. The fab's site is blocked from here, and search extracts of its pages contradict each other (smallest via hole 0.15 or
0.25 mm, ring 0.13, 0.20 or 0.25 mm). So no limits go in until someone reads the live page. This does not hold up
round one: its boards have two layers.

**Datasheets.** Judging boards 3 and 4 needs the makers' datasheets. Without access to them, those points are "can't tell" and
go to a person.

## 3. Customization

Things users change: stackup, rules, net classes, fab, board shape, own symbols and footprints, silkscreen, logos, drawing
colours, variants, part swaps. One at a time is mostly tested already. Test the pairs that can clash:

| Pair | What may go wrong | Pass means |
|---|---|---|
| Fab changed after routing | Old tracks too thin for the new fab | Each spot is named |
| Project rule looser than the fab's | DRC passes, the fab can't make it | Refused |
| Conditional track-width rule, then route and repair | Rule ignored or lost (**known fault**) | Every track measured from the Gerbers |
| 2 layers to 4, impedance kept | Old widths kept | Told that the widths no longer fit |
| Own footprint, then its library changes | Board keeps the old one | Told, or updated |
| Late part swap to another package (**known: about 25 edits**) | Leftover tracks, wrong part number | At most 5 calls; P2 and P4 pass |
| Variant with parts left out, then package | Left-out parts are ordered | P4 on each variant |
| Logo or text over pads, or on the back | Unreadable or mirrored | Seen in P6 |
| Outline changed after routing | Copper or holes outside | Refused |
| Locked parts, then auto placement | They move | Same position to the micrometre |

## 4. Stress

KiCad's own demo boards are the large designs: `vme-wren` (1,508 parts, 37 sheets), `jetson-agx-thor-baseboard`
(1,125), `video` (189). Always work on a copy.

| Test | Pass means |
|---|---|
| Read, check, move one part, save, on `vme-wren` | Correct count; only that part changed; time and memory written down |
| 200 mixed edits, then undo all; seeds kept | Files byte for byte as at the start |
| Two tools writing the same file; two servers on one project | No edit lost without a message |
| Killed at 50 random moments while saving; disk full | The old or the new file, whole; never "saved" when it wasn't. **After `storage-layer`**: known to fail before |
| One server, 500 calls | No growth in memory, no slower at the end, no leftover files |
| Slow machine: one core | Time limits give a clear message, never a pass |
| `route_board` (**known: 307 s for 44 connections**) | Ends within its time limit; says what is still open |

## 5. Edge cases

| Group | Cases | Pass means |
|---|---|---|
| Names | Spaces, `ü`, Chinese, quotes, `/` in net names, a very long path, two parts called R1 | Kept in every file, also in the parts list |
| Units | `4k7`, `4,7k`, `1M` and `1m`, `µ` and `u`, `8MHz`, inches | Right number or refused; never a guess |
| Other language | Computer set to German and Turkish | Same files as in English |
| Projects | Empty folder, only a schematic, only a board, missing sheet, cut-off file | Clear message, "not checked" |
| Old files | KiCad 9 (`vme-wren` is one) and 7; 8 if we find a file | Opened and converted only when told; the old file kept |
| Read-only | File, folder, file open in KiCad | Refused, nothing half written |
| Values | 0, negative, 1e30, not a number, empty text | Refused, names the argument |
| Parts | 1 pin, 1,000 or more pins (KiCad's FPGA symbols), no pads, no footprint | Same pin count at the end |

## 6. Order

By the harm a miss would do, cheap ones first.

| | Test | Harm | Cost |
|---|---|---|---|
| 1 | Outside package check, with its six faults | Wrong board, unnoticed | Low |
| 2 | Units, values, names | Wrong number | Low, scripts |
| 3 | Rules and fabs that clash; outline changed; variants | Wrong board | Low, scripts |
| 4 | Undo, read-only, old files, damaged projects | Lost work | Low, scripts |
| 5 | Boards 3, 4 and 5: current, heat, battery | Wrong board, maybe fire | High, an assistant each |
| 6 | Crash, full disk, two writers | Lost work | Medium; after `storage-layer` |
| 7 | Boards 2, 1, 7, 6, 8 | Wrong board | High |
| 8 | Late part swap; large designs; routing time; long runs | Time | Medium |
| 9 | Boards 9 and 10; logos, colours | Smaller | Medium |

**Four cores:** at most three heavy jobs at once (routing, DRC, simulation), and never a timing test beside them. Each
job gets its own copy of the project and of KiCad's settings folder.

**First round, about 3 hours**

| Time | Job A | Job B | Job C |
|---|---|---|---|
| 0:00 to 0:45 | Outside check and its six faults | Units, values, names | Undo, read-only, old files |
| 0:45 to 2:15 | Board 3 | Board 4 | Clashing rules, fabs, variants, outline |
| 2:15 to 2:45 | Outside check of 3 and 4 | Planted faults of 3 and 4 | Damaged and empty projects |
| 2:45 to 3:00 | Timing of `route_board`, alone | | |

These times are estimates. What we measured: `check_board` 2 to 4 minutes, a package about 1 minute.

**Limits for the round.** An assistant stops at 90 minutes or 250 calls and reports what it has. Assistant boards use the most
allowance, so only two run in round one. Agents report faults; they fix nothing. A wrong board, wrong number or lost file is
fixed before round two; the rest goes on [the list](backlog.md). Every fault found becomes a test.

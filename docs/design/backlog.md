# The one list

Started again on 22 December 2026, after the user said we were going round in circles. The supervising session decides; this session keeps the
list and says when something breaks the rule.

**The rule.** A new find holds up main only if it makes the tool worse than main is today. Everything else goes on the list below, sorted by
how much it would hurt a user. What the user asks for directly goes ahead of the list.

## Goes into main now, and nothing else

| Item | State on 22 December, 15:30 |
|---|---|
| Last validation fixes: open supply pin, swapped I2C, LMR16006 voltage, parts placed at an angle | Being fixed. The placement fix is on `bugfix-intent-units` (PR 24) |
| Input filter that can't reach "passed"; a given connector range behind a divider | Being fixed |
| JLCPCB's limits for part holes, layer count and copper weight | [Values ready](fab-limits-jlcpcb.md), being built in |
| Clean test runs on Linux and Windows | Windows needs a repair that is only on `cpu-and-usb`, see below |

**The Windows repair doesn't need PR 20.** PR 20 adds 11,600 lines: AVR, RP2040 and simulated USB. The repair is four commits, about 160
lines: cf84d8b, 2bbda07, b2c6566, a8bb61b. We put them on 0efddd5 in a trial copy. Only the end of one test file clashed. Leave out the
test "motor current was lost in rounding" there: it needs 575fd4e, which doesn't come across cleanly. The three tests with a circuit only
pass on Linux. The seven with firmware need a compiler we don't have here. **No Windows run has shown yet that the repair works.**

PR 24 also holds order-package work beyond this table. It is written; it goes in as it is, or only its placement fix does. Nothing more is added.

## After main

### 1. A wrong board or a lost design, without a warning

| | Item | What happens to the user |
|---|---|---|
| 1 | `storage-layer`, alone | A save that fails half way can destroy the design |
| 2 | No capacitor on a chip's supply (D5); USB lines swapped (D4); programming lines swapped (D12) | Dead board that passes |
| 3 | LED the wrong way round (D9); five-pin part on a three-pin footprint (D2) | Part of the board is dead |
| 4 | V-cut panels: 0.4 mm, and the cut between boards counts as an edge | Copper cut open when the boards are snapped apart |
| 5 | A local name can hide that two global nets are joined | A short that only gives a warning |
| 6 | The outside package checker, with its six planted faults | We wouldn't notice our own wrong package |
| 7 | F10: `run_firmware` takes firmware for another chip (PR 23, on top of PR 20) | "Works" for the wrong chip |
| 8 | Labels beside the wrong part | Wrong part soldered by hand |
| 9 | PCBWay's and OSH Park's limits against their own pages; smallest plain holes and slots | A board the fab can't make |
| 10 | Enable pin held off (D3), I2C pulled up too high (D6), boot pin (D13) | Dead board. Each needs the chip maker's document |

### 2. Says "done" when it wasn't

| | Item | What happens to the user |
|---|---|---|
| 11 | F11: refuse unknown arguments | A misspelt option is ignored |
| 12 | The track-width rule with a condition is ignored or lost by routing and repair | Tracks too thin, unless DRC is read |

### 3. The user is stuck or loses time

| | Item | What happens to the user |
|---|---|---|
| 13 | F12: changing goals in the intent; analog inputs count as inputs | The gamepad can't reach "passed" |
| 14 | Late part swap | About 25 edits for one part |
| 15 | `route_board` has no time limit | 5 minutes for 44 connections |
| | `open_in_kicad` starts `.exe` files on every system (read in 0efddd5) | Opening KiCad fails on Linux and macOS. Small fix |
| 16 | The drawing rework (`kicad-polish` after c25e264) | Drawings harder to read |
| 17 | Messages: "0.0 resistors, want 1.0–1.0 resistors"; no "add pull-ups" in the I2C text | Unclear, not wrong |
| 18 | Fewer tools by default (47) | Slower, more mistakes by the assistant |

### 4. New abilities

| | Item | Note |
|---|---|---|
| 19 | PR 20: AVR, RP2040, simulated USB | Written. The user asked for more processors |
| 20 | USB with real, existing drivers | Asked for by the user |
| 21 | Voltage and current work: `analog_check`, `circuit_props` | Asked for by the user |
| 22 | PR 19: interrupts for generated chips | Written |
| 23 | Other chip models, `test-tools` | |

**Testing.** The converter and motor driver boards run as soon as the first commit is there. What they find goes on this list by the same rule; they
don't hold up main. Their final verdict waits for item 6. The rest is in [the test plan](test-phase.md).

## Not now

The 107 bogus `sec_*` blocks, DMA for shipped chips, stress at the highest supply, a fourth example board, one door to pcbnew.
Each comes back when it gave a user a wrong result.

## Limits

1. One branch at a time is being made ready. At most two others get new code.
2. A branch stops growing at 1,500 changed lines of our own code or after one day.
3. One audit per finished piece, not per commit. A new push cancels the older test run of that branch.

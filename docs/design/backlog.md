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
| Clean test runs on Linux and Windows | The Windows repair comes with PR 20, see below. First run with all of it: 675cdcb, still going |

**PR 20 goes in too, with a limit.** It adds 11,600 lines: AVR, RP2040 and simulated USB. We advised taking only the Windows repair out of it. The
supervising session decided to take all of it: its audit is finished, and the Windows run going now tests it as a whole. The limit: if the runs on 675cdcb
show any failure that comes from the new abilities, PR 20 comes out and the recipe below is used. Nothing in AVR, RP2040 or USB is
repaired in front of main.

**Corrected after the method audit, 22 December, 21:10.** The Windows run on a8dd484 did not test PR 20 as a whole. It skipped 56 of 1,277
tests: 13 of 14 for the RP2040, 9 of 12 for USB with a real Linux driver, 14 of 48 for the shared simulator tests, all 14 of
`test_circuit_props`. ATmega328P (21 of 22) and the simulated STM32 USB (20 of 22) did run. Linux skipped none. So for the RP2040 say
"tested on Linux only". The test setup says openly that these are skipped on Windows; we had read that and didn't raise it.

We read its changes to code that people use today and found no harm: it opens a network port only when asked and only for the same
computer, and fetches its simulators only by a separate command, checked by their hashes. We read `firmware.py`, `cosim.py`, `fwsim.py` and
`usb_overlay.py`, and ran nothing. **We did not read the rewritten test bench** (`bench.py`, 660 lines changed).

**Recipe for the repair alone** (about 160 lines): on 0efddd5, take cf84d8b, 2bbda07, b2c6566, a8bb61b in that order. b2c6566 clashes at the end of
`tests/test_cosim_gamepad.py` only: keep `test_a_run_stops_before_its_memory_runs_out`, leave out
`test_circuits_whose_motor_current_was_lost_in_rounding_start` (it needs 575fd4e, which clashes in three files). In our trial the three
tests with a circuit only passed on Linux; the seven with firmware were not run. Not proven on Windows.

PR 24 also holds order-package work beyond this table. It goes in as it is; nothing more is added.

**From the method audit, before main** (wording and test setup, no product code):
- `all tests` prints the skipped tests per system and fails on any that isn't on an agreed list. Today it goes green if every test is skipped (ran).
- PR texts say only what the evidence shows: skips, what wasn't audited, which commit a result belongs to.

## After main

### 1. A wrong board or a lost design, without a warning

| | Item | What happens to the user |
|---|---|---|
| 1 | `storage-layer`, alone | A save that fails half way can destroy the design |
| | `run_firmware` deletes every `.txt` file in the `out_dir` it is given (read in main, `firmware.py:1003`). Small fix: only its own files | The user's own notes are gone |
| 2 | No capacitor on a chip's supply (D5); USB lines swapped (D4); programming lines swapped (D12) | Dead board that passes |
| 3 | LED the wrong way round (D9); five-pin part on a three-pin footprint (D2) | Part of the board is dead |
| 4 | V-cut panels: 0.4 mm, and the cut between boards counts as an edge | Copper cut open when the boards are snapped apart |
| 5 | A local name can hide that two global nets are joined | A short that only gives a warning |
| 6 | The outside package checker, with its six planted faults | We wouldn't notice our own wrong package |
| 7 | F10: `run_firmware` takes firmware for another chip (PR 23, built on PR 20) | "Works" for the wrong chip |
| | A connector whose opening can't be told (most barrel jacks) sits in the middle of the board: section "passed", only a note. Should be "partly checked". Main has it too | The plug can't be plugged in |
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
| 19 | More of that kind: jumpers, ST and Zephyr firmware | After PR 20. The user asked for more processors |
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

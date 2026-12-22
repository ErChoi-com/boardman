# What we work on, and in what order

22 December 2026. This is a recommendation; the supervising session decides. The test for every item: does it stop a wrong board, a wrong number, or a real obstacle for a user?
If not, it waits.

## The merge comes first

Nothing has been merged since 18 December. What decides the date:

- **No automatic test run on GitHub has finished clean yet:** 8 finished, 8 failed. The first
  runs with the CI repairs are still going.
- **One drawing fault keeps it red.** The base branch fails `test_07c` (11 wires cross, limit 0). `kicad-polish` at 4438119
  still fails it with 1 crossing, at J1 (ran). So no branch can be clean until that last crossing is fixed.
- **Runs are slow and pile up.** One takes 1.5 to 2.5 hours. Every push starts a new one and the old ones go on: 29 jobs were running
  at once, 8 of them for older `voltage-checks` commits.

## Limits

1. One branch at a time is being made ready to merge. Everyone's fixes for it come before new work.
2. At most **two** other branches get new code. Each session has one branch; the rest pause.
3. A branch stops growing at 1,500 changed lines of our own code or after one day. Then it gets fixes only, until merged.
4. A new push cancels the older test run of that branch. Push finished pieces, not every step.
5. One audit per finished piece, not per commit.

## Before the combined merge

| Item | Why |
|---|---|
| CI repairs (PR 18) | Without them nothing can be clean |
| False-OK fixes (PR 21), with the package note | Wrong boards called OK |
| `number-fixes`, with D1 (open CC pins) and missing I2C pull-ups | Dead boards that pass |
| `voltage-checks` as it is at 121d975 | Wrong numbers. **Stops growing now**: audit fixes only |
| `kicad-polish`: the last crossing and the router audit. **Nothing new** | Needed for a clean run |
| Capital M in the intent | "8M" is read as 0.008 (ran), so a limit is silently wrong. Refuse it and ask for the full number |

## After it, in this order

| | Item | Why, or the condition |
|---|---|---|
| 1 | `storage-layer`, alone | A failed save can destroy a design. It touches everything, so it goes in by itself |
| 2 | PR 20: AVR and USB as pushed; then the backend split and RP2040 | All written. The last two go in as commits of their own once audited, so they can't hold up the first. No further chips before that |
| | GPIO interrupts for generated chips | Moved up by the supervising session: the user asked about new chips |
| 3 | F10: `run_firmware` refuses the wrong chip and reports missing hardware | A false OK. Same file as PR 20, so after it |
| 4 | F11: refuse unknown arguments | "Done" when it wasn't |
| 5 | PR 19 as pushed: interrupt wiring | Finished. First drop its three old copies of `voltage-checks` commits; they conflict |
| 6 | Fault rules D2, D9 with "LED without a resistor", D10 with power pins marked no-connect, D5; then D4, D11, D12 | Dead boards that pass |
| 8 | F12 intent editing; analog inputs count as inputs | Goals can't be fixed today; the gamepad can't pass |
| 9 | Labels beside the wrong part; late part swap | Wrong hand assembly; 25 edits for one swap |
| 10 | The three assistant boards (scorecard part B), then the 47-tool default | The runs decide the default |

`test-tools` goes in whenever it is ready, if it changes tests only.

## Not now

| Item | What would bring it back |
|---|---|
| The 107 bogus `sec_*` blocks, sources for copied values | A generated chip that users can run. None can today |
| DMA for shipped chips | A real firmware that fails without it. F10 will show which |
| D3, D6, D13 and the boot pin check | The chip maker's manual; we can't open it from here |
| Stress at the highest supply | After the gamepad and SenseNode pass. The gap is already told |
| Conditional track-width rule, `route_board` time budget | A board where they gave a wrong result or stopped the user |
| Fourth example board | The three assistant boards come first |
| One door to pcbnew, `kicad-module` merge, import cycles | KiCad 11, or a fault they cause |

## Asked for by the user, beside the merge

These two take both places for new code. The other sessions only fix what the merge needs.

- **USB with real, existing drivers** instead of our own simulated host, on its own branch. First find out where it runs:
  as an ordinary user, on Windows, and in the test runs. Keep the simulated host for where it can't. Every result says
  which one was used.
- **Voltage and current work**: `analog_check` and `circuit_props`, on a new branch, not on `voltage-checks`.

What the user asks for directly goes ahead of this list. We only advise on order and cost.

## If this advice is ignored

| Advice | What happens otherwise | How sure |
|---|---|---|
| Don't merge PR 21 without the CC and pull-up fix | A board that gets no power, or a dead sensor, is called "passed" | Sure: we ran it |
| Refuse capital M | A limit is a billion times too small, and nobody is told | Sure: we ran it |
| Fix the last crossing first | No clean test run, so no safe merge | Sure for that test. Others may fail too |
| Stop growing branches | More conflicts and slower test runs | Likely |
| The "not now" list | Later merges and higher usage; no wrong board | A judgement |

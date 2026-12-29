# Boardman: where it stands (23 December 2026)

Boardman (called tracewright until today) lets Claude design KiCad boards, check them, simulate their
firmware and make the order files.

## In short
- **PR 18 is merged** (27 December): `main` is the version described here.
- **The simulation code is audited.** 14 serious faults, repaired in a pull request of their own; the rest are in known-faults.md.
- **NodeX is built again.** Its saved files joined 19 nets in 7 groups. Now every pin is compared with its script. Not built on real hardware.

## What was done
| Part | Result | Where |
|---|---|---|
| Honest checks | A check says passed, failed, partly checked or not checked. It no longer passes what it never looked at | PR 18 |
| Design faults | Overloaded parts, shorted nets, wrong voltages and boards that differ from their schematic are caught | PR 18 |
| Order files | JLCPCB's limits by layers and copper weight. Your own files are no longer deleted | PR 18 |
| More chips | ATmega328P and RP2040 run firmware. USB works with real Linux drivers | PR 18 |
| Tests | 13 parts on Linux and Windows. A skipped test must be on an agreed list | PR 18 |
| Chip model generator | ADC proof on the build chips: 177 of 177 correct, 85 before. Two chips still needed code of their own | PR 19 |
| Drawings | SenseNode is clean. 3 of 13 test parts fail. NodeX had 17 overlaps and has none since it was built again | PR 26 |

## What went wrong
- PR 18 was called ready twice before it was.
- Some fixes caused new faults. Audits caught them.
- Too many sessions and audit rounds ran at once, so it cost more than it should have.
- The drawing layout is brittle: one spacing change moves whole sheets.

## What is left, in order
1. PR 18: all tests green, finish the audit of the simulation code, fix what is serious, merge.
2. PR 19: put the new name in, test it together with PR 18, merge.
3. Drawings: one text measure for the placer and the check.
4. NodeX: a first real board.
5. The smaller faults in [known-faults.md](known-faults.md).

## Unfinished branches
| Branch | What it holds |
|---|---|
| `small-fixes` | Firmware property fixes, tests |
| `storage-layer` | Safer saving and undo |
| `test-tools` | More tests for the editing tools |
| `package-check` | A second, outside check of order files |
| `conn-faults-wip` | Old draft, already replaced by PR 18 |
| `kicad-polish-handover` | Scripts and audits for the drawings job |

They still use the old name and are not tested against the newest version.

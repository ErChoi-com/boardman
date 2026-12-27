# Audit log (modelgen-accuracy)

One standing auditor is continued at every commit-sized checkpoint, before the push. It is given the
diff, the commands and the before/after `evaluate` files, not the author's conclusions. Findings are
must-fix / should-fix / note. Every must-fix is fixed before pushing, or answered with evidence.

## Checkpoint 1: interrupt ownership, numbered ranges, combiners (pre-push)

Input: the generator diff, the evaluate files for HEAD (496; 494 combiner-aware) and the candidate (543),
and the loadcheck outputs.

The auditor re-ran evaluate and confirmed the candidate is byte-identical to the files given. It
confirmed that 496 → 494 is a measure change only (+4/−6 blocks; imxrt enet/enet2 is a correct
exposure, since line 114 is not generated).

| # | class | finding | done |
|---|---|---|---|
| M1 | must-fix | Load fell from 21/21 to 17/21: E08 arity on f103/f777 (a named list `[Trigger, Commutation]` into one combiner input), E43 on h7/l552 (DMA outputs beyond `numberOfChannels`) | fixed by M2 and M3; loadcheck run again (below) |
| M2 | must-fix | `_combined`/`repl_text` mis-wire named lists and one output to several lines (`IRQ -> nvic@9 \| nvic@10`) | named lists split like ranges; slots keyed by (block, connection, output, line); each output gets its own input; tests `test_repl_text_ors_outputs_that_share_a_line_through_a_combiner`, `test_combiner_keeps_an_outputs_other_lines` |
| M3 | must-fix | More numbered outputs than the class's channel count (l552 dma, h7 bdma, f103 dma1) | `numberOf*` set to highest source + 1 when, in every example of the class, it equals that example's numbered-source count (first tried per example: f103 dma1 then took 5 from another example, so made class-wide); test `test_build_counts_channels_like_the_examples_do` |
| M4 | must-fix | Ownership corrupts SVDs where a number names a sub-unit (imxrt PWM1_1..3, SAM TC0/TC1/TC2) | sibling runs taken only to non-empty, non-self, existing, not-busy siblings; a bare name is not given to an owner that keeps lines of its own; a line stays on a busy holder only when every block it names declares lines of its own. A first, broader guard cost L552 TIM5 and L0x3 USART1 and was narrowed. Test `test_numbers_naming_sub_units_are_not_other_peripherals` |
| S1 | should-fix | Report missing the imxrt enet/enet2 loss, the measure's +4/-6 and the "HEAD = 494" row | in irq_wiring.md |
| S2 | should-fix | Ownership inside `read_svd` changes validate.py's SVD grade | moved into `chip_svd`; `read_svd` stays raw; test `test_read_svd_keeps_the_interrupts_as_written` |
| S3 | should-fix | Unflagged collateral: L0x3 LPUSART1 keeps TIM22; MAX32650 PT/PTG 11-input combiner | listed in irq_wiring.md (LPUSART1 is fixed by ST's tables in commit 2) |
| S4 | should-fix | Duplicates: `_indexed_lines` vs `_line_groups`, `irq_owners` on `USART3_8`, `_irq_key` vs `_irq_role`, the numbered-conn regex repeated | one number parser `_numbers` (two numbers are a range, more a list) used by `_line_groups`, `_indexed_lines` and `irq_owners`; one `_numbered(conn)` helper. `_irq_key`/`_irq_role` kept on purpose: the key keeps numbers and strips only the leading owner, the role strips digits anywhere; stated in irq_wiring.md |
| N | note | Combiners where Renode wires directly; hybrid gap with kept shipped blocks; timer1/8 Trigger/Commutation (pre-existing); unused `combined` field; overwrite edge case in `_own_interrupts` | combiners and hybrid gap reported; Trigger and Commutation now each get their own input; `combined` field removed (`read_repl` resolves the combiner instead); an owner's existing line is never replaced |

The auditor checked a sample of gains and the 4 generator losses against the reference-manual vector
tables and found them correct for the real chips. It had no Agent tool, so it ran no Haiku workers; it
listed the slices it would have sent.

After the fixes: evaluate 547 without ST's tables, 551 with them; the svdrepl tests pass.

## Checkpoint 2: commit 1 as committed (c276649) + ST's tables (stdata.py), report

**Input.**
- Diffs: c276649 itself, checkpoint 1 → c276649, and the uncommitted ST work.
- Evaluate files: HEAD 496/494, checkpoint 1 543, c276649 547, with ST 551.
- loadcheck.

**Auditor's checks.** It re-ran the tests (96 pass). It read the finished loadcheck run (21/21, totals as at
HEAD) and checked the code it came from, but did not re-run it (corrected at checkpoint 3). It confirmed every
per-chip number in the report and that M1-M4 and S1-S4 of checkpoint 1 are fixed. c276649 was pushed (draft
PR #19); none of these findings was against its code, though the auditor gave no explicit clearance. Its findings concern the ST work and the report:

| # | class | finding | done |
|---|---|---|---|
| M1 | must-fix | `STM32H7x5_CM4` matched the single-core H725/H735/H7P5 too, so H745's tables mixed in other parts' peripherals (PWR 129/132, IWDG 3) and dropped 53 real ones | parts must have the named core; H7's ST coverage rose from 19 to 48 judged blocks; test `test_device_pattern_reads_x_as_any_part` covers H725/H7P5 |
| M2 | must-fix | l552 rtc: ST files the non-secure RTC only under RTC_S 3. The SVD and RM0438 give 2, so commit 2 replaced a right reading with ST's error. dmamux likewise | general TrustZone rule in `stdata._non_secure`: when ST gives a block only `X_S` lines and the SVD declares that `X_S` and its twin `X` on the block, use `X`. rtc → 2, dmamux → 27; test added |
| M3 | must-fix | "62 blocks went from wrong to right" was wrong (+67/−10) | the report is rewritten from the files; HEAD → now is +70/−10 |
| M4 | must-fix | The 735 → 738 paragraph claimed the code was the same | rewritten from the auditor's run of 93401a6 on today's inputs (738/647/574/590/490) |
| M5 | must-fix | The ST column is circular once the generator reads ST's tables | `MODELGEN_VENDOR_TABLES=0` generates from the SVD alone; the report's = ST column comes from SVD-only runs. evaluate prints "by construction" or "independent" |
| M6 | must-fix | wba52 is paired with the STM32U5Gx SVD, so it was judged against U5 tables (18 of 87 disagreements) | evaluate judges a pair by a vendor's tables only when the SVD's family is the chip's (`same_family`) |
| S1 | should-fix | `STM32L15xC` matched the 48-pin parts of every flash size | one letter after a full line is the flash letter: `^STM32L15..C`; test added |
| S2 | should-fix | Commit 2 vs commit 1 not split out | commit 1 → now listed (+13/−6), every loss listed and explained |
| S3 | should-fix | timer8 Trigger/Commutation still half wired | cause: `learn` kept one output per line. Several outputs on one line are now learned together as a list; one line per list, any further line unwired and reported. A first version gave lists two lines and broke h7/wba52 load (E08); fixed before commit; test added |
| S4 | should-fix | Placeholders in the report | filled; compare is marked not yet measured |
| S5 | should-fix | stdata re-implemented the x wildcard and CORE_SUFFIX | stdata uses `svdrepl.wildcard`; CORE_SUFFIX moved to common.py and shared with pair.py |
| S6 | should-fix | Output depends on an optional input | README says so; evaluate prints whether the tables were read |

**Same checkpoint, from the parent session (the user's direction: fix root causes, not symptoms).**
- The name-based ownership rules were replaced, not extended:
  - the SVD's declarations stand;
  - the vendor's tables state ownership where they exist;
  - names only give lines to peripherals that declare none, marked as guesses in the .repl.
- The earlier guards are removed:
  - the busy-holder rule;
  - the sub-unit rule (`_self_named`);
  - "no name names the holder";
  - the bare-name rule.
- The single-output fallback is removed.
- Copied counts are reported.
- evaluate fails on unexplained losses (`EVAL_AGAINST`, `gen/losses.tsv`).

## Checkpoint 3: the root-cause rework (9b1e46f)

The auditor re-ran, from the committed code:
- the default run: 554, = ST 304/342, 87 Renode ≠ ST, exit 0 against the start of the branch;
- the SVD-only run: 538, = ST 274;
- the per-chip table and the 87-row disagreement list.

All reproduce. Load is 21/21, read from the finished run. The auditor checked that the run used the committed
code; it did not re-run loadcheck. 101 tests pass. All checkpoint-2 findings are confirmed fixed.

| finding | kind | what was done |
|---|---|---|
| none | must-fix | – |
| S1: the SVD-only run against commit 1 fails the loss gate (11 unlisted losses: f103 timer1, nine l071 blocks, l552 timer4) | should-fix | Added to `gen/losses.tsv`, tagged "SVD only", with the SVD misfiling each one comes from |
| S2: `_indexed_lines` over SVD names and the "by order" range fallback wire lines from names without the guess mark (SVD only: −5 and −1 block if removed; no effect with ST's tables) | should-fix | Next commit: mark both in `provenance()`, or remove "by order" |
| S3: ST's per-signal data is used only when no role matches. F0 timer1 wires only Break on line 13, though ST puts BRK, UP, TRG and COM there. The set measure and provenance cannot see it | should-fix | Next commit: wire every output a signal on the line names. The strict scorer counts it |
| S4: roles learned from a list carry the whole list into the cross-example fallback. It does not fire in this set | should-fix | Next commit: key list conns by the full signal set, with a test |
| S5: "0 guessed lines wired" holds only with ST's tables; the SVD-only run wires 37 marked guesses | should-fix | Report gives both figures (below) |
| `irq_owners` sibling-run expansion changes no block in either mode | rule that can go | Next commit: remove it, or keep it with a test that needs it |
| `_count` matches array names by substring and is untested | note | Copied counts no longer use register arrays (strict-scorer commit) |

**Cause or symptom:**
- `_own_interrupts` is a cause fix.
- `_non_secure` reconciles two sources and names no chip.
- Per-signal agreement is sound for lines; which names it picks is arbitrary.

**Corrections to the checkpoint-2 entry:**
- The auditor did not re-run loadcheck; it read loadT.txt and checked the code it came from.
- It gave no explicit clearance of c276649. Its must-fixes concerned the ST work and the report.
- It did check l552 rtc against the SVD and RM0438.

## Checkpoint 4: strict scorer and the checkpoint-3 should-fixes (1bb4357)

The auditor re-ran every row from each commit's own files, extracted read-only with `git archive`, on
Renode 1.17.0 and 1.17.1.
- My eval files reproduce byte for byte on 1.17.0; their totals match on 1.17.1.
- 110 tests pass.
- Its own table is the one now in `reports/strict_scores.md`.

| finding | kind | what was done |
|---|---|---|
| M1: the "start of branch (93401a6)" row was 2ad8e4d's numbers. The branch base is 2ad8e4d; 93401a6 gives found 647, set 489, exact 478 | must-fix | Row relabelled 2ad8e4d; 93401a6 added as its own row |
| M2: the 9b1e46f rows showed a patched generator (sourced 8/14); clean 9b1e46f is sourced 0/0, copied 464/791 | must-fix | Clean values shown; the earlier draft's patch is named |
| M3: tables must be on 1.17.1, with 768 shipped and alif at 0/29 stated; the 1.17.0 rows pair a 1.17.1 classes.json | must-fix | 1.17.1 table first; alif row and the classes.json pairing stated; 1.17.0 kept for history |
| S1: the stated causes of set-right, wire-wrong were wrong (no DMA order, no timers) | should-fix | Corrected: f0 dma 7 vs 5 channels; l071 i2c2/3 ErrorInterrupt on the shared line |
| S2: the 105 wiring misses had no cause breakdown | should-fix | The auditor's 7-group table added, with whose error each is; the wba52 "different lines" group is open |
| S3: values only the generated block sets are never scored (87 on 61 blocks); links to nonexistent blocks are dropped on both sides | should-fix | Stated in the report's description of `props` |
| S4: "neither rule changes a score" hid what removing them costs; `_irq_key`/`_irq_role` role matching is unmarked | should-fix | Reworded with the costs; role matching listed as unmarked |
| N1: "default output stands for the whole block" is keyed on the catalogue's IRQ default, not a chip; removing it loses 100 blocks and gains none | note | Kept |
| N2: `_own_interrupts` has no effect with ST's tables; `irq_owners` sibling expansion still has no effect | note | Kept for non-ST chips and a unit test; open |

## Checkpoints 5 and 6: voltage and current checks (outside modelgen)

These commits answer the user's request to improve voltage and current checking. They are on branch `voltage-checks` (draft PR #22). The first three are also here, as 5de6f32, c8bd7b2 and 97d7d4a. Not run: anything needing KiCad 10. ngspice tests ran here.

**Checkpoint 5** audited 5de6f32 and c8bd7b2, which read schematic values as drawn. The auditor confirmed from KiCad's source that SI `M` is mega, and that kicad-cli 7.0.11 exports `1M` as `1Meg`.

| finding | kind | what was done |
|---|---|---|
| S1: `1,000` read as 1, where KiCad reads 1000 | should-fix | KiCad's comma rule (97d7d4a) |
| S2: the netlist side read with RKM, which ngspice lacks | should-fix | `ngspice_value`; an RKM token is flagged (97d7d4a) |
| S3: intent strings read with SPICE rules (`8MHz` → 8 mHz) | should-fix | design_check is the bugfix session's file; sent to it |
| S4: `1/4W` and `5%` read as values; `1E3` and `1Megohm` refused | should-fix | Fixed (97d7d4a) |
| N1–N5: old vs new readings on the repo's 140 values; no false mismatches on shipped boards | note | Kept |

**Checkpoint 6** audited 48bf766: dc_currents and stress._dc_parts. Fixed in 7566695; each must-fix has a test built from the auditor's probe.

| finding | kind | what was done |
|---|---|---|
| M1: a three-pin diode part crashed `check_stress` | must-fix | "not checked: more than two terminals" |
| M2: per-part Kirchhoff on a subcircuit grounded inside gave wrong-sign currents silently | must-fix | No per-part rule for X; those parts stay unknown |
| M3: LED1 (element DLED1) missed, and the check said "doesn't apply" | must-fix | Diodes selected by LED, element letter or ref |
| S1: a Kirchhoff failure did not void the other checks | should-fix | They become not checked, with no currents |
| S2: the new checks could mark a power-path part as covered | should-fix | Coverage is worked out before them |
| S3: MOSFETs always unknown; VDMOS read with 4 nodes | should-fix | Terminals on one node merged; VDMOS from its .model. check_voltages' `_elements` still has `M: 4` (not my file) |
| S4: X parameters read as nodes, .subckt bodies read as top-level, L/E/H branch currents unused | should-fix | Fixed |
| S5: connector_pin is a budget, not a measurement | should-fix | Labelled as one; judged only where the rail's power enters |
| S6: part_power said "doesn't apply" when it should say "not checked"; RV/RT dropped | should-fix | Fixed; resistors left out by element letter |
| N2: false Kirchhoff failures above about 1 kV, from rshunt's leak | note | Limit adds abs(V)/1e12 per node |
| N4: a broad except hid solver bugs | note | A solver fault is raised |
| `simulate.ngspice_value` and `dc_currents.token_value` are copies of one rule | note | Open: simulate.py is the supervisor agent's file |

**Checkpoint 7** audited 178b5b6 (rail and regulator budgets) and 02642d7 (analog_check verdicts) on voltage-checks. Fixed in e6dfaca.

| finding | kind | what was done |
|---|---|---|
| M1: a board whose every check was waived read "passed" | must-fix | "not checked" |
| S1–S4: switch_current for discrete switches; heat naming an unwalked regulator; chip counting on rails | should-fix | Fixed: `_chips_on` counts power_in pins, and untyped pins count too |

**Checkpoint 8** audited e6dfaca and 121d975. No must-fix.

| finding | kind | what was done |
|---|---|---|
| N1: flyback diode across a motor judged as a plain diode | note | Kept as a need: "not modelled yet: not checked" (local, analog-local) |
| N2: LED asked for a power rating; D3's reason generic | note | part_power skips diodes; the reason names the unsimulated part (local) |
| N3: top-level "passed" while some verdicts are partly checked | note | Planned on the merged base: open needs make it "partly checked" |

## Checkpoint 9: GPIO to EXTI routing, EXTI class measured in Renode

The auditor audited afcfb83 (modelgen-accuracy). Every number in `gpio_exti.md` reproduced, and every row of
the firmware table is backed by a run. There was no must-fix.

| finding | kind | what was done |
|---|---|---|
| S1: the probe rule ranked shown gaps above similarity, so an unprobed class counted as clean | should-fix | An example is replaced only by a class with fewer shown gaps and a higher net (offsets shown read minus shown unhandled); unmeasured offsets count for no class. Test with a far, unprobed class. Evaluate unchanged: 592 classes, 24/322 links, 0 unexplained |
| S2: the report listed 2 of the 21 class changes | should-fix | All listed, including F746 UART4/5/7/8 (renamed usart4/5/7/8) and SAM E70 FDCAN, now `CAN.MCAN` |
| S3: "models" overstated a read probe | should-fix | Reworded; write-ignored registers named as a blind spot |
| S4: "clears RPR1 only … never clears" came from an uncommitted firmware variant | should-fix | Claim removed |
| (d): STM32WBA_EXTI defects cited from master's source only | should-fix | Now cited from Renode 1.17.1: the run, plus the auditor's register writes |
| N1–N3: port numbers only partly sourced; SYSCFG to EXTI line list copied; G431 syscfg `+0x2A` | note | First two listed in the report's unknowns; the third predates this change |

## Checkpoint 10: our own EXTI, the link split, six more families

The auditor audited 588fd67 (modelgen-accuracy) from a clean copy. The tests, loadcheck, link split, family
runs, controls and planted faults all reproduced. Two must-fixes, fixed in the next commit.

| finding | kind | what was done |
|---|---|---|
| M1: Renode's F1 counted as wrong; its STM32F1AFIO takes the ports as a property and routes them (checked in Renode) | must-fix | linksplit: a port link where Renode's port-select block names the ports in a property is "not comparable" (test). Split now ours 261, Renode wrong 16/1553, not comparable 11/139; losses.tsv reason corrected |
| M2: the masked-line item passed on F303, which had no line 2 interrupt (EXTI2_TSC listed under the left-out TSC) | must-fix | Positive control: a second byte makes the firmware clear line 2's pending bit and unmask it, and a new PA2 edge must count 1. The old F303 model now fails it. The generator wires an EXTI output that an interrupt's name gives, only as a gap below Renode's class's highest wired output (L151's outputs are unknown), or on a line the SVD shows for ours (test) |
| S1: IMR reset value 0 against the SVD's 0xFFF80000 | should-fix | mask1Reset/mask2Reset from the SVD's resetValue; the register test checks a direct line works after reset with no IMR write |
| S2: "rising edge in RPR1" vacuous on F4-layout EXTIs | should-fix | Reads n/a there |
| S3: F103 AFIO found with STM32_SYSCFG, inside the found/exact gains | should-fix | Said in the report; not changed |
| S4: clock bits unchecked; F303's IOPAEN silently missing | should-fix | Report says so; not changed |
| S5–S7: "not comparable" described too narrowly; loadcheck run predated the rename; baseline not named | should-fix | Report corrected; loadcheck re-run on the final code (21 load); baselines named |
| Notes: U575's secure alias has no port inputs; L552's copied wake-up lines | note | Listed in the report's unknowns |

After the fixes:
- **Tests:** 124 pass.
- **Evaluate:** 658 found, 593 classes, 554 exact, 42/330 links, 0 unexplained.
- **Loadcheck:** all 21 chips load.
- **Firmware:** G431, C011 and the six families pass every applicable item.
- **Planted faults:** each is caught by the firmware run.

## Checkpoint 11: RA events, timer pins, 27 families (aceee5d, 7763fa6, 184f1ed and fixes)

The auditor audited 15f7893..184f1ed from a detached copy (`audit11.md`). Its main question was whether the
counting is honest.
- The numbers matched the raw files.
- The scorer did not change: hex ranges were rescored both ways, with no difference.
- The denominator change (330 → 337) is 7 newly judged blocks, all scored wrong.

Seven must-fixes.

| finding | kind | what was done |
|---|---|---|
| M1: pins with no AF number written `@None`; C531 dropped 5 timers and 3 ports at load, and the family run called it "not checked" | must-fix | No link is written for such a pin; the notes list them (test, mutation caught). family_run reports a timer, USART1 or port block missing from a loaded model as FAILED. C531 now drops nothing and passes all 7 items |
| M2: G071/G07x/G081 lost IMR1's reset (EMR1 at the same offset in the SVD, read last) | must-fix | IMR1's fields and reset are read by name (`named` in chip_svd); mask1Reset 0xFFF80000 on all three (test with both registers at 0x80, mutation caught) |
| M3: "17 blocks" of new links; the not-comparable row left out | must-fix | Report: 352 new not-comparable links on 57 blocks (139 → 491), of which 17 blocks went right → wrong; row added |
| M4: a family did get worse (WBA52 68 → 122 wrong links, 2/10 → 0/10 right; F777 12/12 → 4/12), invisible to the block-level loss check | must-fix | Stated in the report, with the loss check's limit |
| M5: hand-written not_run reasons, contradicting `_about`; N657 could be run | must-fix | not_run removed; facts() decides and names what is missing. N657 now runs: it needed the vector table sized to its lines (USART1 159) and the harness to find ports by address (ours named them gpioportA). It passes all 7 items |
| M6: F1 "passed" with irq.c writing MODER into CRL; clock enables matched by GPIOAEN only | must-fix | facts() refuses a GPIOA without MODER at 0x00 (F1: not run, said why); enables under ST's namings (IOPxEN, GPIOPxEN), port B's added, and a missing one stops the run (test, mutations caught) |
| M7: "seven files, 56 blocks" counted stm32f429.repl, which only `using`s stm32f4.repl | must-fix | Six files, 45 distinct blocks; 56 scored |
| S1: `_about` said Renode ships none of the families | should-fix | Corrected: ten of the 27 |
| S2, S7, S10, S12: score vs split wording; F103's reason; fixes not visible in the 21-chip score; decimal/hex | should-fix | Report corrected |
| S3: lumped "not checked" reason | should-fix | The missing item is named |
| S4: H7, H7RS, WL unchecked for a firmware limit | should-fix | Said in `families.md` |
| S5: `event_links` adding outputs the example left unlinked was untested | should-fix | Test added (mutation caught) |
| S6: pinlinks docstring claimed a refusal the code does not make | should-fix | Docstring corrected |
| S8: F103 gpioPortG reason in losses.tsv | should-fix | Already reads "not comparable" |
| S9: F429 is F4's file, so "two chips" can be one | should-fix | Not changed; noted here |
| S11: G071 lptimer wake-up links dropped with the new EXTI class; C531's numberOfAFs copied | should-fix | Not changed; noted here |

After the fixes:
- **Tests:** 130 pass.
- **Evaluate:** identical to before the fixes. The F1 and G0 fixes cannot show in the 21-chip comparison.
- **Loadcheck:** 21 chips load.
- **One common family run:**
  - 19 families pass every applicable item;
  - 7 are not run, each with a reason the code gives;
  - WB does not load.

**Second pass, same round (`audit11b.md`).** The auditor checked the fixes above against reruns, which
matched exactly. It also checked the merge: outside modelgen/ it brings nothing new and loses nothing from
668e899. Checkpoint 10's repairs (15f7893), which only their author had checked, were audited here too.

| finding | kind | what was done |
|---|---|---|
| A1: WB's "does not load" was our bug: `newchip.drop_block` could not drop a block whose text starts with comment lines | must-fix | Fixed (test, mutation caught). WB55 now loads with its ADC dropped; not run for its EXTI map, as WL |
| A2: "What 101 counts" misstated two figures | must-fix | 49 follow ST; 7 match neither (fdcan1: ours wrong); 16 have no ST judgement; 29 other makers |
| A3: the firmware check called independent of the SVD | must-fix | Reworded: its addresses, interrupts, offsets and clock bits come from the same SVD |
| A4: RCC left out of the generation table; missing lists cut; gaps column incomplete; WBA52-only credit; H7/H7RS mixing; USB v4 families vs models | must-fix | Table and gaps column now generated from `gens_m11.json`, with all entries; RCC added and ranked; notes on WBA52 credit, H7RS under H7, families vs models |
| Untested: a block missing from a loaded model reported as FAILED | should-fix | Test |
| 15f7893 untested: linksplit's `_takes_ports` in `classify`, the masked-line positive control, item 4 n/a, `named_exti_lines` in `generate` | should-fix | Tests for each (verdicts moved into `irq_run.verdicts`); each mutation caught |
| 15f7893: mask2Reset read by offset | should-fix | Read by name, as IMR1 (test, mutation caught) |
| linksplit gave the F1 property reason to any not-comparable port link | should-fix | Only where the property rule applies |
| Test count 130 vs 131 | note | 136 now |

After the second pass:
- **Tests:** 136 pass.
- **Evaluate:** byte-identical to before (144/337 links, 554/658 exact, 0 unexplained).
- **Loadcheck:** 21 chips load.
- **Family run:** 19 usable, 8 not run with the code's reasons, none fails to load. Only WB55's model changed.
- **`losses.tsv`:** 54 entries. 28 come from ST's tables and were not checked further, 21 were checked
  against a manual, a firmware run or Renode, and 5 are our own guesses, said so in the repl.

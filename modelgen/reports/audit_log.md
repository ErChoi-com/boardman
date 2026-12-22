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

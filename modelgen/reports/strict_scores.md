# A stricter measure, and what it shows

The interrupt score up to now (`irq_ok`) counted a block as right when its set of interrupt line numbers
equalled the shipped file's. That cannot see:
- swapped Event/Error lines;
- reversed DMA channels;
- an output missing from a shared line;
- a wrong constructor value;
- a missing link to another block;
- an extra block.

`gen/evaluate.py` now also scores each of these. The old column stays so that earlier figures stay comparable.

## What is scored

For each shipped block the generator found (same address):

| column | right when |
|---|---|
| `irq_ok` (old) | the set of NVIC lines is the same |
| `irq_exact` | the set of (output, line) pairs is the same. Lines behind a `CombinedInput` count as the line it drives. A range's k-th output is on its k-th line. An unnamed `-> nvic@N` is the class's default output (IRQ, or its only output) |
| `links_ok` | the set of (output, target block's address, input) links to blocks other than combiners is the same, so a renamed DMA still counts. Judged only where either side has a link |
| `props` | each constructor value the **shipped** block sets, compared as a number where both are numbers, else as a block (by address), else as text. A value only the generated block sets is not scored: 87 such values on 61 blocks at 9b1e46f (e.g. `priorityMask` on 5 NVICs). A link to a block that exists on neither side is dropped from both sides; there are none today |

Each value is counted under one of three kinds:
- **sourced**: the generator took it from this chip's own data;
- **ref**: it names another block;
- **copied**: it is the matched example's value.

Also counted, per chip: **extra**, the generated blocks at an SVD address where the shipped file has none.

Each kind of error is planted in a small shipped file in `tests/test_modelgen_evaluate.py`, and each must lower its own count:
- swapped lines;
- reversed channels;
- a wrong count;
- a missing link;
- a link to the wrong block;
- an extra block;
- losses named per count.

`EVAL_AGAINST` now reports a loss per count (found, class, interrupt, wiring, links, values), and fails on any
unexplained one. Eval files from before these counts were scored are compared on the first three only.

## Numbers

All rows were re-run by the auditor (checkpoint 4) from each commit's own files, extracted read-only with
`git archive <sha> modelgen/gen`. The supervisor asked for clean checkouts; the auditor used `git archive`
rather than `git worktree add`, which writes to `.git`.

**Inputs:**
- Renode 1.17.1 linux-portable (v1.17.1 release; the version CI uses), and 1.17.0 portable for the history;
- SVDs in `modelgen/dl/svd`;
- stm32-data-generated at e299a0ed4cdbf3577948f2332fa239c990e21a24;
- `gen/classes.json` as committed. That is 1.17.1's class list: rebuilt with `catalogue.py` from 1.17.1's
  assemblies it gives the same 837 classes, apart from two USB namespace renames and a bus flag the committed
  file lacks on 99 classes. So the 1.17.0 column pairs a 1.17.1 class list with 1.17.0's platform files
  (1.17.0's own assemblies give 769 classes).

**Commands:**
- Rows for 9b1e46f and later, with their own code:
  `[MODELGEN_VENDOR_TABLES=0] EVAL_JOBS=8 python3 -I gen/evaluate.py <renode> dl/svd gen/pairs.tsv out.json`.
  For 9b1e46f, this commit's `evaluate.py` is copied in.
- Older rows: that commit's `svdrepl.py`, under this commit's `evaluate.py`, `stdata.py`, `common.py` and
  `losses.tsv`. Renode's files are read with this commit's reader (`read_repl`, `_wires`, `_range_sources`,
  `_numbered`), so that combiners are understood. ST's tables are off, so the generator reads the SVD only.

Columns:
- set = interrupt lines as a set (the old measure);
- exact = (output, line) wiring;
- links, then the constructor values the shipped block sets: sourced, assumed, ref (a reference to another
  block), copied;
- extra = generated blocks the shipped file lacks.

Found is 656 in every row except 93401a6 (647).

**Renode 1.17.1** (768 shipped blocks):

| generator | data read | set | exact | links | sourced | assumed | ref | copied | extra |
|---|---|---|---|---|---|---|---|---|---|
| 93401a6 (the first modelgen commit, before main's later fixes) | SVD | 489 | 478 | 32/230 | – | – | 21/65 | 450/781 | 347 |
| **2ad8e4d** (main; this branch's base) | SVD | 495 | 482 | 29/225 | – | – | 21/65 | 463/791 | 368 |
| c276649 (commit 1) | SVD | 548 | 535 | 29/225 | – | – | 21/65 | 464/791 | 368 |
| 9b1e46f (root-cause commit) | SVD | 539 | 536 | 29/225 | 0/0 | – | 21/65 | 464/791 | 368 |
| 9b1e46f | SVD + ST's tables | 555 | 551 | 29/225 | 0/0 | – | 21/65 | 464/791 | 368 |
| 1bb4357 (this commit) | SVD | 539 | 536 | 29/225 | 5/6 | 3/8 | 21/65 | 456/777 | 368 |
| 1bb4357 (this commit) | SVD + ST's tables | 555 | **552** | 29/225 | 5/6 | 3/8 | 21/65 | 456/777 | 368 |

**Renode 1.17.0** (738 shipped blocks; for history):

| generator | data read | set | exact | links | sourced | assumed | ref | copied | extra |
|---|---|---|---|---|---|---|---|---|---|
| 93401a6 | SVD | 489 | 478 | 32/230 | – | – | 21/64 | 450/781 | 343 |
| 2ad8e4d (base) | SVD | 494 | 481 | 29/225 | – | – | 21/64 | 463/791 | 363 |
| c276649 | SVD | 547 | 534 | 29/225 | – | – | 21/64 | 464/791 | 363 |
| 9b1e46f | SVD | 538 | 535 | 29/225 | 0/0 | – | 21/64 | 464/791 | 363 |
| 9b1e46f | SVD + ST's tables | 554 | 550 | 29/225 | 0/0 | – | 21/64 | 464/791 | 363 |
| 1bb4357 | SVD | 538 | 535 | 29/225 | 5/6 | 3/8 | 21/64 | 456/777 | 363 |
| 1bb4357 | SVD + ST's tables | 554 | **551** | 29/225 | 5/6 | 3/8 | 21/64 | 456/777 | 363 |

Notes on the tables:
- "–" and "0/0" mean the generator records no kind for its values, so they all count under copied or ref.
- The 8 values that move from copied (791) to sourced or assumed (777 + 14 = 791) are this commit's
  relabelling:
  - "sourced" is a count taken from the chip's own numbered lines;
  - "assumed" is a required argument no example sets, taken from the SVD's register array so the block can
    be built, and marked so in the file.
- An earlier draft of this report gave 9b1e46f "sourced 8/14", from a run of 9b1e46f with part of this
  commit patched in. The rows above are 9b1e46f's own.
- An earlier draft also labelled the 2ad8e4d row "93401a6". 93401a6 is the first modelgen commit; this
  branch starts at 2ad8e4d (`git merge-base main HEAD`).

**Which numbers to compare.** The SVD-only rows are the like-for-like comparison with the branch's base. On
1.17.1:
- the set measure goes 495 → 539;
- exact wiring goes 482 → 536.

The ST rows show what reading ST's tables adds. That data does not exist for non-ST chips.

Loadcheck: 21/21 load on both versions, with the same per-chip verdicts as at 9b1e46f. The auditor read the
1.17.1 run; it did not re-run it.

**What 1.17.1 changes, against 1.17.0:**
- **alif_ae822fa0e5597bs0.repl is new:** 29 shipped blocks, **0 found**. The generator makes 1 block from
  its 125-peripheral SVD (AE722F80F55D5AS_HE), because there is no other Alif chip to learn from. It is a
  0/29 row, not a missing one, and loadcheck has nothing to load for it.
- **stm32l552.repl gains `usb: USB.STM32_USB` on line 94** (shipped 40 → 41). The generator wires it right,
  so every row gains 1 on both set and exact.
- **stm32h7.repl:**
  - the USB blocks change class (`STM_USB` → `DesignWare_USB_OTG`);
  - `priorityMask` changes, and a tag is added;
  - one more reference is shipped: ref goes from 21/64 to 21/65, and the generator does not get it.
- **More extra blocks** on chips whose files did not change (f0, f103 and g0 +1 each; wba52 +2, among them
  lpgpio1 and sec_lpgpio1). L552's new USB block is an example of `STM32_USB`, so those chips' USB blocks
  now get a model.
- Renode's file ≠ ST: 87 → 86. That is L552's USB, now in Renode's file.

## Where the exact wiring is wrong (1bb4357, ST's tables read, 1.17.0: 105 blocks)

**Right as a set, wrong exactly (3).** None is a different order:
- stm32f0 dma: the generator makes 7 channels and Renode 5, so channels 5 and 6 on line 11 are extra.
  RM0091 gives 7 for F09x, so this is the same Renode/RM disagreement as `numberOfChannels`.
- stm32l071 i2c2 and i2c3: ST puts both the event and the error signal on one line. The generator wires
  ErrorInterrupt there as well; Renode wires EventInterrupt only.

**All 105, by cause** (the auditor's breakdown):

| count | what happens | examples | whose |
|---|---|---|---|
| 43 | Renode leaves the block unwired; the generator wires it | fe310 uart, imxrt gpio1–7 and trng, l552 rng | Renode omission, pending a check of each against its RM vector table |
| 22 | a different class was chosen, so the outputs differ | l552 exti, fdcan1 and rtc; imxrt gpTimer1; f777 uart7 | generator (matching) |
| 12 | the generator wires lines Renode does not | Ethernet 61 → 61, 62 on f4/f429/f746; ltdc; k6xf uart0; sam_e70 gem | to check: the second line is real per ST, so possibly Renode's omission |
| 11 | different lines | wba52 usart1/2, lpuart1, i2c3 (46 → 61 …); k6xf eth; f777 ltdc 88 → 89 | **generator, cause open** (wba52 is paired with the U5Gx SVD) |
| 8 | the generator misses some lines | exti on f0/f4/f429; f103 dma2 channel 5; imxrt enet and enet2 | generator |
| 6 | Renode wires it; the generator leaves it unwired | sam4s tc0_1_2, tc3_4_5 and rstc; imxrt pwm2; h7 and l151 exti | generator (no output known) |
| 3 | same lines, other outputs | above | Renode/RM (f0 dma); Renode omission (l071 i2c) |

Only the 10 regressions among these are in `losses.tsv`, since that file lists losses against an earlier
run. Settling each group against the RM vector tables is open.

## What the strict measure shows

- **Links are the largest gap.** They are right on 29 of the 225 blocks where either side has one, at every
  stage. The generator writes no DMA requests and no GPIO→EXTI wiring, so a button interrupt never fires on a
  generated chip. This is next.
- **Copied values: 321 of 777 differ from Renode's file.** Five properties cover 254 of them:
  - GPIO reset values (mode, pull, speed): 72;
  - clock frequencies: 76 (60 timers, 10 Renesas peripheral clocks, 6 others);
  - `numberOfAFs`: 41;
  - `invertedAFPins`: 24;
  - the STM32 series enum: 17.
  Each has a source on the chip's side: the SVD register reset values (stated, not inherited), ST's
  tables and the family name.
- **Values from the chip's own lines: 5 of 6.** The miss is stm32f0 DMA `numberOfChannels`: 7 from its
  numbered lines vs Renode's 5. RM0091 gives DMA1 7 channels on F09x, so this is a Renode/ST
  disagreement, not a generator error.
- **Assumed values: 3 of 8.** The five misses are nRF52840 `numberOfEvents`, taken from SVD register arrays
  sized for the IP's largest instance (TIMER0-2: 6 `EVENTS_COMPARE`, Renode 4; RTC: 4 vs 3). These were
  counted as sourced at 9b1e46f. They are now marked "assumed", in the file and in the score.
- **Extra blocks: 363.**
  - 107 should not exist. They are `sec_*` TrustZone secure aliases on L552 (50) and WBA52 (57): a second
    model of the same hardware with its own state.
  - The other 256 appear to be real blocks Renode's file lacks (GPT, SPI, timers, ADC, UART, SDMMC, QSPI,
    CRYP). This is not yet checked kind by kind.

## Generator changes in this commit (audit checkpoint 3 should-fixes)

- **Every output a vendor signal on the line names is wired** (`_line_outputs`). On F091, ST puts BRK, UP,
  TRG and COM of TIM1 on line 13. The generated block wired only BreakInterrupt there; it now wires all
  four, as Renode's f0 file does (exact wiring 550 → 551 on 1.17.0). A class's default output (IRQ) stands for the
  whole block, so a one-line timer does not get per-signal outputs as well.
- **An output list learned from an example is keyed by the full set of vendor signals on its line**
  (`BRK+COM+TRG+UP`). It is used only for that same set and is never matched by name. Before, each signal
  carried the whole list into other chips.
- **A signal's output is learned only when the example names it**, not from a class default (`-> nvic@N` or
  `IRQ`).
- **Two remaining name rules are now marked as guesses** in the generated file and in `guessed`:
  - a DMA's channel lines read from the SVD's interrupt names (`DMA1_Channel2_3`);
  - the "by order" fallback (the example's k-th line is this chip's k-th).
  Lines marked as guesses: 1 with ST's tables (max32652 PTG, by order), 192 with the SVD alone (155 of
  them DMA channel lines from names). Marking them changes no score. Removing them would cost 5 blocks (names) and 1 (by order) with the SVD alone, and nothing with ST's tables (audit checkpoint 3). Still unmarked: role matching over SVD interrupt names (`_irq_key`/`_irq_role`), worth 6 blocks with ST's tables and 5 with the SVD alone; it matches a role, not an owner.
- **Register-array sizes are no longer taken as stated.** Copied counts no longer use them. Where a
  required argument has no other value, the array size is used and marked "assumed".

## Load

`gen/loadcheck.py`: 21/21 load on both 1.17.0 and 1.17.1, the same per-chip verdicts as at 9b1e46f.

## Not done

- The `irq_owners` sibling-run expansion changes no block in either mode (checkpoint 3). It is kept, because
  `USART3_4` naming USART4 is tested; whether any chip needs it is open.
- Signal → line in the chip description, scored per signal against ST with the generator not reading ST;
  signal → Renode output per class from Renode's C# source. Until then, ST is compared per line set.

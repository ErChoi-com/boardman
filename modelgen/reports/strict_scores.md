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
| `props` | each constructor value the shipped block sets, compared as a number where both are numbers, else as a block (by address), else as text |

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

## Numbers (leave-one-out, 27 chips, 738 shipped blocks, 656 found)

Inputs:
- Renode 1.17.0 portable;
- SVDs in `modelgen/dl/svd`;
- stm32-data-generated at e299a0ed4cdbf3577948f2332fa239c990e21a24.

Command: `EVAL_JOBS=8 python3 -I gen/evaluate.py <renode> dl/svd gen/pairs.tsv out.json`, with
`MODELGEN_VENDOR_TABLES=0` for the SVD-only rows.

The two older rows run that commit's `svdrepl.py` under this evaluate, reading Renode's files with the
current reader so that combiners are understood. The generator in those rows read the SVD only.

| generator | data it read | irq (set, old) | wiring exact | links | values: sourced | assumed | ref | copied | extra |
|---|---|---|---|---|---|---|---|---|---|
| start of branch (93401a6) | SVD | 494 | 481 | 29/225 | – | – | 21/64 | 463/791 | 363 |
| commit 1 (c276649) | SVD | 547 | 534 | 29/225 | – | – | 21/64 | 464/791 | 363 |
| root-cause commit (9b1e46f), sourced/copied split added | SVD | 538 | 535 | 29/225 | 8/14 | – | 21/64 | 456/777 | 363 |
| same | SVD + ST's tables | 554 | 550 | 29/225 | 8/14 | – | 21/64 | 456/777 | 363 |
| this commit | SVD | 538 | 535 | 29/225 | 5/6 | 3/8 | 21/64 | 456/777 | 363 |
| this commit | SVD + ST's tables | 554 | **551** | 29/225 | 5/6 | 3/8 | 21/64 | 456/777 | 363 |

"–": the generator did not record the kind, so those values are counted under copied or ref.
"Assumed": a required constructor argument no example sets, taken from the SVD's register array so the
block can be built, and marked so in the file.

**Which numbers to compare.** The SVD-only rows are the like-for-like comparison with the start of the branch:
- the set measure goes 494 → 538;
- exact wiring goes 481 → 535.

The ST rows show what reading ST's tables adds. That data is not available for non-ST chips.

**Exact versus set.** The set measure overstated wiring by 13 blocks at both the start of the branch and
commit 1, by 3 now with the SVD alone, and by 3 with ST's tables read.

The remaining set-right but wire-wrong blocks are:
- STM32 DMA ranges whose channels Renode wires in a different order;
- timers whose shared line Renode wires through other outputs.

`wires_missing` and `wires_extra` in the eval file list them per block.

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
  four, as Renode's f0 file does (exact wiring 550 → 551). A class's default output (IRQ) stands for the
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
  them DMA channel lines from names). Neither rule changes a score; they are marked, not removed.
- **Register-array sizes are no longer taken as stated.** Copied counts no longer use them. Where a
  required argument has no other value, the array size is used and marked "assumed".

## Load

`gen/loadcheck.py`: 21/21 load, the same per-chip verdicts as at 9b1e46f.

## Not done

- The `irq_owners` sibling-run expansion changes no block in either mode (checkpoint 3). It is kept, because
  `USART3_4` naming USART4 is tested; whether any chip needs it is open.
- Signal → line in the chip description, scored per signal against ST with the generator not reading ST;
  signal → Renode output per class from Renode's C# source. Until then, ST is compared per line set.

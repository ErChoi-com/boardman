# Interrupt wiring: from the SVD, from ST's tables, and from names last (2026-12-22, branch modelgen-accuracy)

**Where measured.**
- Linux container, Renode 1.17.0 portable.
- `gen/pairs.tsv` as committed: 25 rows, plus the 2 chips Renode loads with ApplySVD, so 27 chips.
- `dl/svd`: the 8 Antmicro-hosted SVDs, fetched again.
- A fresh sparse clone of cmsis-svd-data.
- ST's tables: embassy-rs/stm32-data-generated at e299a0ed4cdbf3577948f2332fa239c990e21a24.
- None of these inputs is committed. "HEAD" is the branch point, 2ad8e4d.

## Why the baseline is 738, not the README's 735

The user's 2026-12-14 run gave 735 / 644 / 571 / 587 / 501 (shipped / found / class / name / irq). HEAD on
today's inputs gives 738 / 656 / 590 / 603 / 496. Both the code and the inputs changed in between:

- **Inputs.** 93401a6, the commit the README's numbers were measured at, gives 738 / 647 / 574 / 590 / 490
  on today's inputs (the auditor ran it). So the new inputs alone account for the 3 extra shipped blocks.
- **Code.** The 9 commits from 93401a6 to HEAD then move found, class, name and irq to 656 / 590 / 603 / 496.
  Those code changes are in g0, f103, f777, l552 and wba52.

Every comparison below is against the 738 baseline measured here.

## The measure changed once, before any generator change

`read_repl` now counts the line behind a `Miscellaneous.CombinedInput` (`x -> combiner@0`,
`combiner -> nvic@L`) as the source's own line. The generator emits combiners and so do Renode's own files,
so both sides have to be read the same way. Read this way, HEAD scores **494**, not 496:

- 4 blocks gain, 6 lose.
- imxrt1064 enet and enet2 are among the losses. Renode ORs them onto line 114, which the generator does
  not produce. That is a correct exposure: the real chip has ENET at 114.

Every irq number below uses this reading.

## Evaluate (leave-one-out, 738 shipped blocks)

The "= ST" column compares the generated lines with ST's tables. It is an independent check only when the
generator did not read those tables, so it is given for the SVD-only runs. ST's data judges 342 found blocks.
stm32wba52 is left out of that count: its pair uses the STM32U5Gx SVD, so ST's data for that SVD is about
another chip.

| generator | found | class | name | irq (Renode's file) | = ST (of 342, independent) |
|---|---|---|---|---|---|
| HEAD | 656 | 590 | 603 | 494 | 229 |
| commit 1 (c276649), name rules over the SVD | 656 | 590 | 603 | 547 | 285 |
| now, SVD only (`MODELGEN_VENDOR_TABLES=0`) | 656 | 590 | 603 | 538 | 274 |
| **now** (ST's tables read where they exist) | 656 | 590 | 603 | **554** | (304, by construction) |

Found, class and name do not move: only interrupts changed.

- HEAD → now: **+70 / −10** blocks.
- commit 1 → now: +13 / −6.

Per chip, irq (rows that change, or that ST's data covers; = ST from the SVD-only generators):

| chip | shipped | HEAD | commit 1 | now, SVD only | now | ST judged | = ST: HEAD | commit 1 | now, SVD only | Renode != ST |
|---|---|---|---|---|---|---|---|---|---|---|
| stm32f103 | 33 | 24 | 26 | 25 | 30 | 24 | 17 | 20 | 19 | 1 |
| stm32f429 | 51 | 42 | 47 | 47 | 47 | 36 | 30 | 33 | 33 | 6 |
| stm32l552 | 40 | 31 | 36 | 36 | 36 | 31 | 21 | 26 | 25 | 6 |
| stm32f0 | 32 | 24 | 25 | 25 | 27 | 25 | 20 | 21 | 21 | 7 |
| stm32f4 | 49 | 42 | 47 | 47 | 47 | 35 | 29 | 32 | 32 | 5 |
| stm32f746 | 51 | 39 | 49 | 49 | 49 | 37 | 24 | 32 | 32 | 5 |
| stm32f777 | 50 | 39 | 44 | 44 | 46 | 35 | 26 | 29 | 29 | 7 |
| stm32g0 | 37 | 27 | 33 | 33 | 30 | 29 | 17 | 25 | 25 | 7 |
| stm32h7 | 70 | 37 | 41 | 41 | 42 | 48 | 31 | 37 | 37 | 27 |
| stm32l071 | 33 | 17 | 27 | 18 | 27 | 23 | 0 | 15 | 6 | 9 |
| stm32l151 | 28 | 21 | 21 | 21 | 21 | 19 | 14 | 15 | 15 | 7 |
| stm32wba52 | 25 | 8 | 8 | 9 | 9 | 0 | 0 | 0 | 0 | 0 |

### Every block that got worse

`evaluate.py` with `EVAL_AGAINST=<earlier eval.json>` lists each block whose found, class or interrupt got
worse. It exits 1 if any is not explained in `gen/losses.tsv`. Against HEAD there are 10 losses, all
explained. On each one, Renode's file leaves the block unwired, and the generated lines are the ones the
reference manual's vector table gives. The auditor checked the RM vectors for all but l552 rtc.

| chip | block | Renode | generated | source |
|---|---|---|---|---|
| stm32g0 | fdcan1, fdcan2 | none | 21, 22 | ST, RM0444 |
| stm32g0 | i2c1 | none | 23 (event and error) | ST, RM0444 |
| stm32g0 | i2c2 | none | 24 | ST, RM0444 |
| stm32h7 | bdma | none | 129-136 | ST, RM0399 |
| stm32l071 | i2c1 | none | 23 | ST, RM0377 |
| stm32l071 | rtc | none | 2 | ST, RM0377 |
| stm32l071 | usart1, usart2 | none | 27, 28 | ST, RM0377 |
| stm32l552 | rtc | none | 2 | SVD and RM0438 (ST files only the secure RTC_S 3) |

These are listed as losses because the measure counts them, not because they are wrong. They were not
tuned away.

**The SVD-only run loses 11 blocks against commit 1.** This was expected: commit 1's name rules moved lines
away from the peripheral the SVD declares them under, and the rework no longer does.

- stm32l071 (L0x3 SVD): adc1, spi2, timer3, timer6, timer7, timer21, timer22, usart4 and usart5. The SVD
  shifts these lines onto the neighbouring peripheral.
- stm32f103 timer1: TIM1_UP and TIM1_TRG_COM are filed under TIM10 and TIM11.
- stm32l552 timer4: the SVD gives TIM5's line 48 to TIM4.

ST's tables state all of these correctly, so the default run (with the tables) has none of these losses.
Where no table exists, the SVD's statement stands.

## What changed in the generator (all general; no chip is named in the code)

1. **Ownership comes from data that states it.**
   - `chip_svd` = the SVD as written, then the vendor's own tables, then names as a last resort.
   - **The SVD's declarations stand.** A line stays on the peripheral the SVD declares it under. A holder
     that the line's name names keeps it under its own part of the name (`TIM1_BRK_TIM9` → `TIM1_BRK`).
   - **ST's tables** (`gen/stdata.py`) replace a peripheral's lines where ST covers it, per signal.
     - An SVD name stands for a group of parts. A peripheral is used only where every part with it puts each
       signal on the same line; line names may differ between parts (F103: `TIM1_BRK` vs `TIM1_BRK_TIM9`).
     - With a core suffix (`STM32H7x5_CM4`), only parts that have that core count. Before this fix, the
       pattern also took the single-core H725, H735 and H7P5.
     - One letter after a full line is the flash letter (`STM32L15xC` → `STM32L15..C`).
     - The SVD's own lines that ST gives to no other peripheral are kept.
     - TrustZone: where ST lists a non-secure block only under its secure `X_S` line, and the SVD declares
       both that `X_S` and its twin `X` on the block, the SVD's non-secure `X` line is used (L552 RTC 2,
       DMAMUX1_OVR 27).
   - **Names, last.** Only a peripheral that declares no lines, and that nothing else gives one, gets a line
     from an interrupt name that names it (`TIM9` from `TIM1_BRK_TIM9`).
     - The line is recorded as a guess, and the generated .repl says so in a comment.
     - The earlier special cases (sub-unit numbers, busy holders, "no name names the holder", bare names)
       are removed. They existed only because lines were being moved off the peripheral that declares them.
2. **No output is taken because it is a class's only one.** A line that no example's output and no
   role-named output fits is left unwired, and the .repl says which line and why. This applies even when the
   class has a single output: STM32F4_RCC's only output is `Timer9Reset`, a reset line. The earlier
   "named like an interrupt" filter is removed.
3. **Counts come from this chip.** A `numberOf*` value is set from the chip's own numbered lines (when every
   example of the class counts its outputs that way) or its own register array. Otherwise the example's
   value is kept, and the .repl says it was copied.
4. **Several outputs on one line are learned together.** F103's TIM8 drives Trigger and Commutation on 45.
   The role now learns both, so generated timers wire both. Before, the last one learned overwrote the other.
5. Kept from commit 1:
   - range numbers are kept (`_irq_key`, then `_irq_role`);
   - numbered channels are wired;
   - outputs sharing one NVIC line are ORed through a `CombinedInput`, one input per output.

What the generated models now say about themselves (leave-one-out, all 27 chips, ST's tables read):

- **0 lines wired from a name alone** with ST's tables read. With the SVD alone, **37** are wired from a name
  and marked: f103 1, f746 6, f777 6, g0 9, h7 6, l071 5, l552 4 (L0x3 USART1 27, TIM2 15, SPI1 25). Two
  further name rules are not yet marked (audit checkpoint 3, S2): `_indexed_lines` over SVD names and the
  "by order" range fallback, worth 5 and 1 blocks with the SVD alone and none with ST's tables.
- **315 lines left unwired** because no known output drives them. Most are on Renode RA (96 on r7fa6m5b),
  imxrt1064 (28) and stm32h7 (22).
- **221 `numberOf*` values copied** from an example.

## Where Renode's files and ST's tables disagree

Listed separately; nothing was tuned to either. On 87 of the 342 found blocks ST's data covers, Renode's file
≠ ST's tables. Most are blocks Renode leaves unwired, or wires only partly (one line of an I2C's event and
error pair, part of a DMA). Some are ST's errors:

- l552 rtc: ST files only the secure RTC_S 3 at the non-secure address.
- l552 dmamux: ST gives DMAMUX1_S 28.

The generator uses the SVD's non-secure lines for both. The full list (ST's raw data):

```
stm32f103 dma2: Renode [56, 57, 58, 59, 60] ST [56, 57, 58, 59]
stm32f429 flash_controller: Renode [] ST [4]
stm32f429 exti: Renode [1, 3, 6, 7, 8, 9, 10, 23, 23, 23, 23, 23, 40, 40, 40, 40, 40, 40, 41, 42] ST [6, 7, 8, 9, 10, 23, 40]
stm32f429 ethernet: Renode [61] ST [61, 62]
stm32f429 rtc: Renode [41] ST [2, 3, 41]
stm32f429 rcc: Renode [] ST [5]
stm32f429 ltdc: Renode [88] ST [88, 89]
stm32l552 exti: Renode [2, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26] ST [11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26]
stm32l552 dmamux: Renode [] ST [28]
stm32l552 rtc: Renode [] ST [3]
stm32l552 rcc: Renode [] ST [9, 10, 74]
stm32l552 flashController: Renode [] ST [6]
stm32l552 rng: Renode [] ST [94]
stm32f0 exti: Renode [5, 5, 6, 6, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 12, 12, 23, 27, 28, 29, 30, 31] ST [5, 6, 7]
stm32f0 i2c1: Renode [] ST [23]
stm32f0 i2c2: Renode [] ST [24]
stm32f0 timer6: Renode [] ST [17]
stm32f0 can: Renode [] ST [30]
stm32f0 rtc: Renode [] ST [2]
stm32f0 rcc: Renode [] ST [4]
stm32f4 flash_controller: Renode [] ST [4]
stm32f4 exti: Renode [1, 3, 6, 7, 8, 9, 10, 23, 23, 23, 23, 23, 40, 40, 40, 40, 40, 40, 41, 42] ST [6, 7, 8, 9, 10, 23, 40]
stm32f4 ethernet: Renode [61] ST [61, 62]
stm32f4 rtc: Renode [41] ST [2, 3, 41]
stm32f4 rcc: Renode [] ST [5]
stm32f746 ethernet: Renode [61] ST [61, 62]
stm32f746 lptim1Isr: Renode [] ST [93]
stm32f746 rtc: Renode [41] ST [2, 3, 41]
stm32f746 rcc: Renode [] ST [5]
stm32f746 flash_regs: Renode [] ST [4]
stm32f777 flash_controller: Renode [] ST [4]
stm32f777 uart7: Renode [82] ST [83]
stm32f777 uart8: Renode [83] ST [82]
stm32f777 ethernet: Renode [61] ST [61, 62]
stm32f777 lptim1Isr: Renode [] ST [93]
stm32f777 rtc: Renode [41] ST [2, 3, 41]
stm32f777 rcc: Renode [] ST [5]
stm32g0 exti: Renode [5, 5, 6, 6, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 8, 8, 12, 12, 23] ST [5, 6, 7]
stm32g0 i2c1: Renode [] ST [23]
stm32g0 i2c2: Renode [] ST [24]
stm32g0 fdcan1: Renode [] ST [21, 22]
stm32g0 fdcan2: Renode [] ST [21, 22]
stm32g0 rtc: Renode [] ST [2]
stm32g0 flash_ctrl: Renode [] ST [3]
stm32h7 exti: Renode [1, 2, 3, 5, 6, 7, 8, 9, 10, 23, 23, 23, 23, 23, 31, 33, 35, 36, 37, 38, 39, 40, 40, 40, 40, 40, 40, 41, 51, 52, 53, 61, 71, 72, 76, 82, 83, 84, 85, 86, 86, 93, 94, 95, 96, 100, 115, 119, 127, 128, 129, 130, 131, 132, 133, 134, 135, 136, 137, 137, 138, 139, 140, 141, 142, 142, 142, 146, 149, 149, 149, 149, 149, 149] ST [6, 7, 8, 9, 10, 23, 40]
stm32h7 adc3: Renode [] ST [127]
stm32h7 bdma: Renode [] ST [129, 130, 131, 132, 133, 134, 135, 136]
stm32h7 rtc: Renode [] ST [2, 3, 41]
stm32h7 spi4: Renode [] ST [84]
stm32h7 i2c4: Renode [] ST [95, 96]
stm32h7 lpuart1: Renode [] ST [142]
stm32h7 ltdc: Renode [88] ST [88, 89]
stm32h7 dmamux1: Renode [] ST [102]
stm32h7 usart6: Renode [] ST [71]
stm32h7 usart1: Renode [] ST [37]
stm32h7 uart8: Renode [] ST [83]
stm32h7 uart7: Renode [] ST [82]
stm32h7 i2c3: Renode [73] ST [72, 73]
stm32h7 i2c2: Renode [34] ST [33, 34]
stm32h7 i2c1: Renode [32] ST [31, 32]
stm32h7 uart5: Renode [] ST [53]
stm32h7 uart4: Renode [] ST [52]
stm32h7 usart3: Renode [] ST [39]
stm32h7 usart2: Renode [] ST [38]
stm32h7 rcc: Renode [] ST [5, 144]
stm32h7 lptimer1: Renode [] ST [93]
stm32h7 lptimer2: Renode [] ST [138]
stm32h7 lptimer3: Renode [] ST [139]
stm32h7 lptimer4: Renode [] ST [140]
stm32h7 lptimer5: Renode [] ST [141]
stm32h7 hsem: Renode [] ST [126]
stm32l071 exti: Renode [1, 2, 2, 2, 5, 5, 6, 6, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 12, 12, 13, 23, 27, 28, 29] ST [5, 6, 7]
stm32l071 i2c1: Renode [] ST [23]
stm32l071 flashController: Renode [] ST [3]
stm32l071 rcc: Renode [] ST [4]
stm32l071 rtc: Renode [] ST [2]
stm32l071 usart2: Renode [] ST [28]
stm32l071 usart1: Renode [] ST [27]
stm32l071 lpuart1: Renode [] ST [29]
stm32l071 lptim1: Renode [] ST [13]
stm32l151 spi1: Renode [] ST [35]
stm32l151 spi2: Renode [] ST [36]
stm32l151 spi3: Renode [] ST [47]
stm32l151 exti: Renode [3, 6, 7, 8, 9, 10, 23, 23, 23, 23, 23, 40, 40, 40, 40, 40, 40] ST [6, 7, 8, 9, 10, 23, 40]
stm32l151 dma1: Renode [11, 12, 13, 14, 15, 16, 17, 47] ST [11, 12, 13, 14, 15, 16, 17]
stm32l151 rtc: Renode [] ST [2, 3, 41]
stm32l151 timer5: Renode [45] ST [46]
```

## Known collateral and open items

- MAX32650 PT/PTG, line 59: `PT` declares no lines, so it gets line 59 from PTG's `PT` interrupt as a
  guess. PTG itself is mistyped as STM32F4_EXTI. That is a class-matching error, left as found.
- **Combiners where Renode wires directly:**
  - f4 timer1/timer9 on 24;
  - stm32f0 gets 7.

  Each is a correct OR of the lines both blocks raise. The measure neither rewards nor punishes them.
- **Hybrid gap:** the hybrid (loadcheck, compare) does not combine a generated block with a kept shipped
  block on the same line.
- **Unwired lines:** the 315 are reported in each .repl. Wiring them needs the class's outputs from a
  source (the next step: device trees and drivers).
- **Malformed input:** a range with more sources than lines (`[0-3]` given 2 lines) is passed through as
  it comes.

## Hold-out chips

No rule was written from these chips: stm32l151, sam4s, renesas-r7fa4m1a, imxrt1064.

- stm32l151: 21 → 21. Its = ST goes 14 → 15 (commit 1) → 15 (now, SVD only).
- sam4s, r7fa4m1a: no change.
- imxrt1064: 13 → 11, through the measure change only.

## Load (hybrid models in Renode 1.17.0, `gen/loadcheck.py`)

21 chips have an NVIC and are load-checked.

| | HEAD | now |
|---|---|---|
| load | 21/21 | 21/21 |
| left out | 743 | 743 |
| adjusted | 51 | 51 |
| covered | 2 | 2 |
| pruned | 0 | 0 |
| yielded | 6 | 6 |

The interrupt changes add wiring and combiners and leave some lines unwired. They do not change which blocks
are built.

Two intermediate states failed to load, and both were fixed before commit:

- 17/21: a named list went into one combiner input (E08), and DMA outputs went past `numberOfChannels` (E43).
- 19/21: an output list learned from one line was given a second line (E08 on h7, wba52).

"Loads" is not "works": the wiring is checked only by evaluate and by the reference tests.

## Reference tests (`gen/compare.py`)

Not measured yet: the baseline run of the reference suites on HEAD was still running when this was
written.

## Not measured, and why

- **dts2repl** (data source C): cloned at 3664ee24cce75f1a6b685f98a0cc470d791a0c2d. Installing it
  (`pip install -e`) was refused by this session's automatic permission check, and it was not worked around.
  The comparison waits for the user's go-ahead.
- **Tests:** `tests/test_modelgen*.py` (98 pass) were run with a local pytest plugin that imports
  `kicad_mcp` without wx/pcbnew; the modelgen tests do not touch KiCad. The KiCad suites were not run here:
  - the container's KiCad is 7, which lacks `VIATYPE_BLIND`;
  - the `kicad/kicad:10.0` image pull got Docker Hub's 429 twice.

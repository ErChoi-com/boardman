# GPIO to EXTI wiring, and which EXTI class (2026-12-22, branch modelgen-accuracy)

**What was asked.**
- Generated STM32G431 and STM32C011 models should run real firmware in Renode: a timer interrupt, a received
  serial byte, and a button through EXTI.
- The wiring must come from sourced data, and anything without a source is said to be unknown.
- The leave-one-out comparison with Renode's own STM32 files must score it.

**Where measured.**
- Linux container, Renode 1.17.1 portable, `gen/pairs.tsv` as committed.
- `dl/svd` and cmsis-svd-data as in `irq_wiring.md`. ST's tables: stm32-data-generated e299a0ed.
- New-chip SVDs: modm-io/cmsis-svd-stm32 at e79021accd49bf19bd0b16065f5471fb073ff3ac (`stm32c0`, `stm32g4`).
- None of these inputs is committed.

## What Renode's own files do

Renode's STM32 files wire a pin to an EXTI line in four ways:

| how | files |
|---|---|
| every port straight onto the EXTI lines (`[0-15] -> exti@[0-15]` on each port) | F0, F4, G0, L071 |
| port k to input k of the SYSCFG (`-> syscfg#k@[0-15]`), SYSCFG to the EXTI | F746, F777, H7 |
| port k to input k of the EXTI (`-> exti#k@[0-15]`), STM32WBA_EXTI | WBA52 |
| no link | L552 |

On the chip, the EXTICR register picks which port drives each line. It sits in SYSCFG on F4, F7, G4, H7 and
L0/L1, in the EXTI on C0, G0, L5, U5 and WBA, and in AFIO on F1.

The first form puts every port on the same line, so with it PA1 fires the line that EXTICR gave to PB1. The
firmware below shows this on Renode's own stm32f4.repl. The last form leaves no button working at all.

## Changes

### 1. The measure: per-port links are read

`read_repl` read `syscfg#1@[0-15]` as nothing, so neither the generator nor the score could see these links.
It now reads them as links to input 1 of `syscfg`, and `evaluate.py` scores the input number.

This changes the count only:

| | links judged | links right |
|---|---|---|
| before | 225 | 29 |
| after | 319 | 29 |

The extra judged links are the per-port GPIO links of F746, F777, H7 and WBA52, and the timers' outputs to
GPIO alternate-function inputs (`timer1: 0 -> gpioPortA#08@01`).

### 2. The class: measured in Renode (`gen/classprobe.py`, `gen/class_probe.json`)

Matching register names gave C011's EXTI the class Renode's G0 file uses, `STM32F4_EXTI`. Renode can say
whether that class even reads these registers, so it is now asked:
- `classprobe.py` loads every chip of pairs.tsv;
- it reads each block at every register offset its SVD twin lists;
- it records the offsets the block logs as `Unhandled read`.

A read probe shows only that a class reads an offset without an unhandled-access log, not that it models the
register. A register that drops writes still passes: STM32WBA_EXTI's IMR1 does, as below. So does a class
that reads every offset silently as 0. "Unhandled" is a proven gap; "read" is weak evidence.

| chip, block | class | offsets probed | logged unhandled |
|---|---|---|---|
| stm32g0 exti | STM32F4_EXTI | 18 | 13, among them EXTICR1-4 (0x60-0x6C) and IMR1 (0x80) |
| stm32l552 exti | STM32F4_EXTI | 23 | 17 |
| stm32wba52 exti | STM32WBA_EXTI | 14 | 0 |
| stm32f4 exti | STM32F4_EXTI | 6 | 0 |

**Rule (`nearest`).**
- The names pick the example as before.
- **When the probe changes it:** only if that example's class is shown to leave some of this block's offsets
  unhandled.
- **Who can replace it:** another example similar enough by name (MIN_SIMILARITY), meeting both of:
  - **fewer gaps:** fewer of this block's offsets shown unhandled;
  - **higher net:** more of them shown read, minus shown unhandled.
- **Which one:** the highest net.
- **Counting:** a class counts as missing an offset only when some probed example logged it unhandled and
  none read it. Only chips among the examples count, so a leave-one-out run does not see its left-out chip's
  own file.
- **Unmeasured offsets count for no class**, so a class probed nowhere near this block cannot look cleaner
  than one shown to read most of it and miss one. An earlier form of the rule ranked shown gaps above name
  similarity, which favoured unprobed classes (audit, checkpoint 9).

Evaluate, leave-one-out: classes right went from 590 to 592 of 656 found blocks.

A leave-one-out generation of every chip with and without the probe changes 21 of 1033 generated blocks.

Scored:
- f0, g0 and wba52 rtc gain: now `STM32F4_RTC`, as Renode's files have it.
- g0 exti loses against Renode's file: it gets `STM32WBA_EXTI`, which reads the G0 EXTI's EXTICR and IMR1,
  where `STM32F4_EXTI` logs them unhandled. This loss is listed in `losses.tsv`.

Not scored (Renode's file has no such block, or none at that address):
- **F746 UART4/5/7/8** were `STM32_UART`, copied from the same-named blocks in Renode's stm32f777.repl. They
  are now `STM32F7_USART`, because the probe shows `STM32_UART` leaves 0x18-0x28 unhandled (the F7 USART's ISR,
  ICR, RDR and TDR). This overrides Renode's sibling file. The example is now F777's usart1, so these blocks
  are also renamed `usart4/5/7/8`; the chip calls them UART4/5/7/8, so the names are worse.
- **wba52** fdcan1, fdcan1_ram and their secure twins become `STM32_FDCAN` (from L552) instead of `STMCAN`
  (bxCAN), with its `fdcanRAM` message-RAM block. wba52 sec_rtc becomes `STM32F4_RTC` like rtc.
- **SAM E70** fdcan0/1 (Bosch M_CAN) become `CAN.MCAN`, H7's M_CAN class, instead of `STMCAN`, with its
  `canMessageRAM` block.

### 3. The routing (`port_routing`)

Rules, in order:
- **Where the port select is.** It is in the SVD block whose registers include EXTICR. If the EXTI has one,
  it is the EXTI's; on a TrustZone chip, it is the one on the EXTI's side.
- **Port inputs exist.** If that block's Renode class takes one input per port in Renode's own files
  (STM32_SYSCFG in F746/F777/H7, STM32WBA_EXTI in WBA52), port k goes to input k. A SYSCFG keeps its link to
  the EXTI as its examples have it.
- **No port inputs.** Otherwise every port goes straight onto the EXTI lines, and the model says so ("every
  port on the same lines"). If the EXTI class takes no plain wire either, there is no link, and that is said
  too.
- **A port-input class without EXTICR here.** It loses its link to the EXTI; the C0's SYSCFG is one.
- **The port number k.** It is the letter's place: PA 0, PF 5. It counts as the SVD's when the values the
  SVD lists for EXTICR1's first field are exactly those places. C011: 0, 1, 2, 3, 5 for A, B, C, D, F. G431's
  SVD lists none, so its model says "the letter's place; no table states it".

**Result for the new chips:**
- G431: ports go to `syscfg#0..6`, then SYSCFG to the EXTI (STM32F4_EXTI).
- C011: ports go to `exti#0..3, 5` (STM32WBA_EXTI). The SYSCFG keeps no link.

**Evaluate, leave-one-out: links right went from 29 to 24 of 322.** Every loss is explained in `losses.tsv`:
- F4 and F429, G, J and K (6 links): Renode's file puts every port onto the EXTI lines, and the generator now
  routes them by EXTICR as Renode's F7 and H7 files do. The firmware below shows Renode's way failing and the
  generated one passing.
- L552, D, G and H (3 links): Renode's file has no GPIO to EXTI link. The generated model has one.
- F777 port B gains one.

The other per-block counts are unchanged. Loadcheck: all 21 leave-one-out models load.

## Firmware in Renode (`fw/irq.c`, `fw/irq_run.py`)

`irq.c` is written to the reference manuals (RM0440, RM0490, RM0090, RM0385). It does not follow Renode's
models. It does this:
- TIM2/TIM3 update interrupt every 1000 ticks;
- USART1 receive under RXNE interrupt;
- EXTI line 0 from PA0 and line 1 from PB1, both on rising edges.

IRQ numbers come from each chip's SVD.

`irq_run.py` then:
- runs 10 ms;
- writes 'A' to the USART;
- raises PA0;
- raises PA1, which must not fire, because EXTICR gives line 1 to port B;
- raises PB1.

Results:

| model | timer | serial byte | PA0, line 0 | line 1 from PB1 only |
|---|---|---|---|---|
| Renode's stm32f746.repl (control) | passed | passed | passed | passed |
| Renode's stm32f4.repl | passed | passed | passed | **failed**: PA1 fired line 1 |
| stm32f4, leave-one-out, generated blocks in Renode's file (loadcheck's hybrid) | passed | passed | passed | passed |
| G431, before (ports straight to the EXTI) | passed | passed | passed | **failed**: PA1 fired line 1 |
| G431, now | passed | passed | passed | passed |
| C011, before (STM32F4_EXTI) | passed | passed | **failed**: EXTICR and IMR unhandled, no interrupt | failed |
| C011, now (STM32WBA_EXTI, ports to exti#k) | passed | passed | **failed**: counted twice (see below) | passed |

### The C011 button and Renode's STM32WBA_EXTI

STM32WBA_EXTI is the only Renode class with a G0/C0/WBA EXTI register map, and it routes the ports right:
PA1 is ignored and PB1 is taken. Three defects remain against RM0490 / RM0493. Each is seen in Renode 1.17.1
(1.17.1+20261123gite91f8232b), and the same is in the class's source on renode-infrastructure master
(`IRQControllers/STM32WBA_EXTI.cs`):

1. **Edges filed as falling.** The firmware run's word [6] is 3: lines 0 and 1, raised by rising edges, were
   found in FPR1 (0x10). RPR1 (0x0C) stayed 0. Source: `UpdatePendingValue(pin, true)` for any edge.
2. **Pending flags not write-1-to-clear.** Writing 1 to RPR1 or FPR1 when it is 0 reads back 1, as checked
   in 1.17.1 at checkpoint 9's audit. Writing a set bit only lowers the line, and the bit stays. So the next
   EXTI interrupt (PB1 on the shared EXTI0_1 vector) finds line 0 pending again.
3. **Mask dropped.** Writing 0x3 to IMR1 (0x80) reads back 0, both in the run and in the audit's check. In
   the source it is a register with no fields.

The handler looks at both RPR1 and FPR1, as ST's `HAL_GPIO_EXTI_IRQHandler` does. So PA0 reaches it, but it
is counted twice.

At checkpoint 9 the generator could not fix this, because no Renode class models this EXTI correctly.
Checkpoint 10 below adds our own.

## Checkpoint 10: our own EXTI, the score split, more families

### Our EXTI (`kicad_mcp/data/renode/TracewrightExtiG0.cs`)

One C# peripheral for the EXTI layout of RM0444 (G0), RM0490 (C0), RM0438 (L5), RM0456 (U5) and RM0493 (WBA):
- the port select (EXTICR1-4) inside the EXTI;
- separate rising (RPR1) and falling (FPR1) pending registers, cleared by writing 1;
- the interrupt is IMR AND pending; a direct line (no RT bit) follows its input under its mask;
- port k drives local input k (`gpioPortB [0-15] -> exti#1@[0-15]`), and peripherals use plain wires.

It is written to those manuals, not to Renode's classes. Its arguments come from the SVD:
- **configurableLines1:** the RT fields of RTSR1;
- **lines1:** the IM fields of IMR1;
- **second bank:** where the SVD has RTSR2..FPR2 and IMR2/EMR2 at offsets in this layout;
- **mask1Reset/mask2Reset:** IMR1/IMR2's reset values (C0, G0, U0: 0xFFF80000, the direct lines unmasked).

**Which chips get it (`svdrepl._g0_exti`).** Any EXTI whose SVD has this exact layout of offsets. An F4-layout
EXTI, or a second bank laid out otherwise, keeps Renode's class. `MODELGEN_OWN_MODELS=0` turns it off, for
comparison.

**Packaging.** The processors session's convention:
- `Tracewright<Name>.cs` in `kicad_mcp/data/renode/`, one class per file;
- a generated repl names it on a first line, `// needs: kicad_mcp/data/renode/TracewrightExtiG0.cs`;
- loadcheck, classprobe and the firmware runners `include` each file once, before loading.

`run_firmware` does not read the line yet. Its `includes` list is where it would go, after the merge.

**Where the wake-up wires go.** A peripheral's wire into the EXTI (USART wake-up -> exti@26) carries the
example chip's line number. It is kept only on a line the SVD's IMR fields show, and the repl says it was
copied (`// IRQ -> exti@26: the example's EXTI line, from ...; no table states it for this chip`).

**Checked in two ways:**
- **Register test** (`test_our_exti_behaves_as_the_reference_manual_says`): the real Renode, driven from the
  monitor. It checks the port select, the edge filed in RPR1, the mask, clear on writing 1, no trigger on a
  falling edge, the direct line 19, and a reset (IMR1 back to its reset value, the other registers to 0).
- **Planted faults.** Three constructor flags exist only to break it: pending bits not cleared, both edges
  counted, mask ignored. Each must fail a step of the register test and a check of the firmware.

### The firmware check, now seven items

`irq.c` adds two steps:
- **Masked line.** The firmware enables a rising trigger on line 2 (PA2) but leaves its mask bit clear, so a
  PA2 rise must not interrupt. A second received byte ('B') makes the firmware clear line 2's pending bit
  and unmask it, and a new PA2 rise must then count exactly 1. Without that positive control the item passed
  on F303 with no line 2 interrupt at all (found by the audit).
- **Release.** Releasing PA0 is a falling edge with no falling trigger, so line 0 must still count 1.

The rising-edge item (word [6] = 0) is a verdict too, on G0-layout EXTIs only. On an F4-layout EXTI
there is no RPR/FPR split, and it reads n/a. Renode's log level is set to errors
before the run, because an INFO line once split an echoed label and made a passing run read as "not booted".

Firmware on the generated chips (Renode 1.17.1):

| model | timer | bytes | PA0 | rising in RPR1 | release | masked line, then unmasked | PA1/PB1 |
|---|---|---|---|---|---|---|---|
| Renode's stm32f746.repl (control) | pass | pass | pass | n/a | pass | pass | pass |
| Renode's stm32f4.repl | pass | pass | pass | n/a | pass | pass | **fail** |
| G431, generated | pass | pass | pass | n/a | pass | pass | pass |
| C011, generated, our EXTI | pass | pass | pass | pass | pass | pass | pass |
| C011, our EXTI, faultPendingNotCleared | pass | **fail** | **fail** (line 0 count 286896) | pass | **fail** | **fail** | **fail** |
| C011, our EXTI, faultBothEdges | pass | pass | pass | pass | **fail** (count 2) | **fail** (count 2) | pass |
| C011, our EXTI, faultMaskIgnored | pass | pass | pass | pass | pass | **fail** (count 1 while masked) | pass |

Earlier, C011 with Renode's STM32WBA_EXTI failed four of the seven: PA0, rising in RPR1, release and masked
line.

### More families, port wiring from the SVD alone (`gen/familychips.json`, `fw/family_run.py`)

These are STM32 families Renode 1.17.1 does not ship, one part each from cmsis-svd-data.
- **Memory:** assumed. It is the 16 KB flash and 8 KB SRAM that `irq.c` needs, not the part's datasheet.
- **Everything else from each part's SVD:** block addresses, interrupt numbers (EXTI lines read from the
  names: EXTI2_TSC, EXTI9_5, EXTI0_1), the USART and EXTI register maps, and the clock-enable bits.
- **What is not checked:**
  - Clock-enable bits: Renode does not gate clocks, so no run can catch a wrong bit. The auditor read them
    against the SVDs. One is silently missing: F303's GPIOA enable, whose field is named IOPAEN.
  - A part whose SVD lacks the registers or interrupts `irq.c` needs is reported "not checked". None was.

| part | port select in | EXTI class | now | Renode's classes only | before checkpoint 9 (169c221) |
|---|---|---|---|---|---|
| STM32F205 (F2) | SYSCFG | STM32F4_EXTI | 6 of 6, RPR1 n/a | same | fails PA1/PB1 |
| STM32F303 (F3) | SYSCFG_COMP_OPAMP | STM32F4_EXTI | 6 of 6, RPR1 n/a | same | fails PA1/PB1 |
| STM32L476 (L4) | SYSCFG | STM32F4_EXTI | 6 of 6, RPR1 n/a | same | fails PA1/PB1 |
| STM32L4R5 (L4+) | SYSCFG | STM32F4_EXTI | 6 of 6, RPR1 n/a | same | fails PA1/PB1 |
| STM32U073 (U0) | EXTI | TracewrightExtiG0 | 7 of 7 | fails PA0, RPR1, release, mask | fails PA0, release, PA1/PB1 |
| STM32U575 (U5) | EXTI | TracewrightExtiG0 | 7 of 7 | fails PA0, RPR1, release, mask | fails PA0, release, PA1/PB1 |

The 169c221 column is from the run before the audit, with the older five-item check; the auditor did not
repeat it.

F303 needed a third fix. Its SVD lists EXTI2_TSC (line 8) under TSC, a block the model leaves out, so EXTI
line 2 had no interrupt at all. The generator now wires an EXTI output that an interrupt's name gives
(`2 -> nvic@8`) and says so in the repl. On Renode's class it only fills a gap below the highest wired
output, because how many outputs the class has is otherwise unknown. With the old model, F303 fails the
masked-line item now.

With G431 (G4) and C011 (C0), eight families not shipped by Renode now pass this check. Before checkpoint 9
none did.

Two generator fixes came out of F3 and H7:
- **Port select by role.** A block holding EXTICR, under its own name or a group's (F3's
  `SYSCFG_EXTICR1` in `SYSCFG_COMP_OPAMP`), takes the class of an example that holds one. A Renode
  placeholder memory is not an example. It used to fall to a watchdog class that could not be built, and the
  ports then went straight to the EXTI. H7's SYSCFG is now generated too.
- **Per-port links learned.** A port learned from F746 (`-> syscfg#k`) now keeps its link; it used to be
  dropped. A port with no learned link still routes, taking the pin range from another port's link or from
  an example port.

### The link score, split by whose fault (`gen/linksplit.py`)

"Links right" counts blocks whose links all match Renode's file. It went from 24 of 322 at checkpoint 9 to
42 of 330 now. The 288 wrong blocks hold 3834 individual links, sorted by rule:

| kind | blocks | links | source |
|---|---|---|---|
| ours | 261 | 2142 | Renode's file has it, nothing here shows it wrong |
| Renode wrong | 16 | 1553 | Port links. Renode's file puts every port on the same EXTI line, or has none, where the SVD's EXTICR is a register and nothing in Renode's file selects the port (F0, F4, F429, G0, L0, L1, L5). The firmware's PA1/PB1 check fails on Renode's own F4. Ours: pin p of port k to input (k, p) of the block holding EXTICR |
| not comparable | 11 | 139 | F1's ports (112 links): Renode's STM32F1AFIO takes the ports as a property and selects the port itself, which the audit checked in Renode, so both route. Also wake-up lines we copy that Renode's file lacks (F0, L0, L5, WBA), L071's DMA requests and a SYSCFG-to-EXTI link |

The first version of this split put F1 under "Renode wrong" (1665 links). The audit showed Renode's F1
routes correctly.

A block counts as ours when any of its links is ours, so a GPIO port with right EXTI wiring but missing
pin links counts as ours.

The ours links, by what they are (the number to bring to zero):

| what | links | chips |
|---|---|---|
| pins (timer <-> GPIO alternate functions) | 1364 | eleven STM32 |
| interrupt-controller inputs (Renesas ICU) | 581 | three RA |
| DMA requests | 136 | seven STM32 |
| a peripheral's EXTI line | 45 | six STM32 |
| port select: H7 port K pins 8-15, which the chip lacks (the SVD gives 16 fields) | 8 | H7 |
| target block not generated (RISC-V PLIC) | 6 | three SiFive |
| other | 2 | F4, F429 |

Evaluate, leave-one-out, against checkpoint 9's run (ev_s1):
- **found:** 656 to 658 (F103's AFIO, now found by the role rule, but with STM32_SYSCFG where Renode has
  STM32F1AFIO. It routes because AFIO's EXTICR1-4 sit at 0x08-0x14 as SYSCFG's do. AFIO's MAPR lands on
  SYSCFG's PMC);
- **classes right:** 592 to 593;
- **wiring exact:** 552 to 554 (F103's AFIO counts here too; it has no interrupts);
- **links right:** 24/322 to 42/330.


Every loss against `ev_measure.json` (EVAL_AGAINST; the tool's baseline is the measure change, at 590 and
29/319) is explained in `losses.tsv`. All 21 chips load (loadcheck run on the final code).

## Unknown or not done

- G431's port numbers are by letter; its SVD lists no values. F1 (AFIO) and L0/L1 outputs were not checked
  one by one.
- The SYSCFG to EXTI link is copied from the first per-port example with one, with its line list. That is
  right for 16 lines; a chip with another count would inherit the wrong list.
- class_probe.json is a read probe (see above): write-ignored registers are a blind spot.
- C011's EXTI lines are now the SVD's IM fields (no `numberOfOutputLines`).
- The peripheral EXTI lines (`IRQ -> exti@26`) are copied from another chip's file. They are marked so and
  checked only against the SVD's IMR fields; no EXTI line table is read.
- Family memory is assumed (above). The families were checked once each, with one part.
- U575 also gets `sec_exti`, the secure alias, as a second, independent EXTI with no port inputs. Firmware
  that uses the secure alias gets no button interrupts.
- L552's copied wake-up lines (UART4 30, UART5 31, from H7) probably differ from L5's line table. They are
  marked, and nothing here settles them.
- `run_firmware` does not yet read a repl's `// needs:` line (kicad_mcp/firmware.py, after the merge).
- The C011 run logs `Channel number 0 / 4-7 is out of range, must be in [1; 3]`: a DMA wired for more
  channels than this chip has. That is not part of this change.
- The `= ST` check (SVD-only run) was not repeated: nothing here changes interrupt lines.
- The alternate-function links (timer outputs to pins) are now judged, and the generator writes none. Most
  per-port misses in the score are these.

## Reproduce

```
python -I gen/classprobe.py <renode> gen/pairs.tsv                 # gen/class_probe.json (about 2 min)
EVAL_AGAINST=<earlier eval.json> EVAL_JOBS=8 python3 -I gen/evaluate.py <renode> dl/svd gen/pairs.tsv out.json
python -I gen/loadcheck.py <renode> gen/pairs.tsv <out dir>
python -I gen/newchip.py <renode> gen/pairs.tsv gen/newchips.json <out dir> stm32g431 stm32c011
RENODE=<renode>/renode python -I fw/irq_run.py <out dir> stm32g431=<out dir>/stm32g431.repl \
    stm32c011=<out dir>/stm32c011.repl stm32f746=<renode>/platforms/cpus/stm32f746.repl
python -I gen/newchip.py <renode> gen/pairs.tsv gen/familychips.json <fam dir>
RENODE=<renode>/renode python -I fw/family_run.py gen/familychips.json <fam dir> <out dir>
MODELGEN_OWN_MODELS=0 python -I gen/newchip.py ...                 # the "Renode's classes only" column
python -I gen/linksplit.py out.json <renode> dl/svd gen/pairs.tsv [split.json]
```

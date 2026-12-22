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

The generator cannot fix this: no Renode class models this EXTI correctly. It picks the one that models the
most, and the run shows what that leaves.

## Unknown or not done

- G431's port numbers are by letter; its SVD lists no values. F1 (AFIO) and L0/L1 outputs were not checked
  one by one.
- The SYSCFG to EXTI link is copied from the first per-port example with one, with its line list. That is
  right for 16 lines; a chip with another count would inherit the wrong list.
- class_probe.json is a read probe (see above): write-ignored registers are a blind spot.
- `numberOfOutputLines` stays the example's, and the model says so. C011 has 24, from WBA52.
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
```

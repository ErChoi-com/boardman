# Wrong links that are ours, by cause (2026-12-22, branch modelgen-accuracy)

**What was asked.**
- Take the wrong links that are ours (261 blocks at checkpoint 10). Group them by cause, not by block.
- Rank the causes by what ordinary firmware uses first: clocks, GPIO, UART, SPI, I2C, timers, ADC, DMA, EXTI.
- Fix the top causes at the root, and check after each fix that no family gets worse.

**Where measured.**
- Renode 1.17.1 portable, `gen/pairs.tsv`, leave-one-out over the 21 shipped chips.
- `gen/linksplit.py` gives each wrong link its kind and cause.
- "Gets worse" is evaluate's loss check (`EVAL_AGAINST` the previous step).
- The firmware check (`fw/irq_run.py`, `fw/family_run.py`) was run after each step.

## The causes

At checkpoint 10 our wrong links fell into these causes:

| cause | links | blocks | what firmware it touches | done |
|---|---|---|---|---|
| a timer's channels to and from the GPIO pins (alternate functions) | 1364 | 11 STM32 chips | GPIO, timers (PWM out, input capture) | **yes, from ST's pin table** |
| Renesas RA: a peripheral's interrupt to the ICU (ELC event number) | 581 | 3 RA chips | UART, I2C, timer interrupts: every RA interrupt | **yes, from Renesas's event table** |
| DMA requests | 136 | 7 STM32 chips | DMA | no (below) |
| a peripheral's EXTI wake-up line | 45 | 6 STM32 chips | EXTI (wake-up) | no |
| interrupt to a block not generated (RISC-V PLIC) | 6 | 3 SiFive | interrupts | no |
| port select: H7 port K pins 8-15 | 8 | H7 | EXTI | no |
| other | 2 | F4, F429 | | no |

Clocks have no links in Renode's files, and SPI/I2C/ADC links occur only inside the DMA and RA causes.
That puts the pins first, since GPIO and timers come before the rest. The RA cause comes next, because it
breaks UART and I2C interrupts on all three RA chips.

## 1. RA interrupt events (`svdrepl.event_names`, `event_links`)

An RA peripheral's interrupt reaches the ICU as an ELC event. Its number differs per chip and is in no SVD.
The generator copied the example chip's numbers. RA4M1's I2C0 receive went to event 39 (RA2E1's) instead of
0x35.

**Source.** Renesas FSP, `ra/fsp/src/bsp/mcu/<group>/bsp_elc.h`, commit
d685696e94ce5f0ab26969db7e7a66201457e23a. It is kept in `modelgen/dl/fsp-elc/` and not committed. For example:
`ELC_EVENT_IIC0_RXI = (0x035)` for RA4M1, which matches Renode's own file.

**The rule.** No event is named in the code.
- **Learning.** For each example link, the event names carrying that number in the example chip's table give
  the output's name, with the block's instance made a slot: sci0's ReceiveIRQ is `SCI{n}_RXI`.
- **When a class is trusted.** At least two chips must show it, and no output's names may disagree between
  examples. RA port pins (one chip per class, and each chip's own pin assignment) are therefore not used.
- **No evidence.** A number the example's table lacks counts for nothing. RA6M5's file wires GPT output 80 to
  event 0x110, which its table does not have.
- **Generating.** The chip's own table gives the number. An output whose event the chip lacks is not wired,
  and the repl says so. Outputs the example left unlinked are wired where the chip has their event.
- **The ICU itself.** `highestEventNumber` becomes the table's highest event, and `numberOfExternalInterrupts`
  becomes the highest ICU_IRQn + 1. RA2's per-group `eventToInterruptLink` is dropped on a chip whose table
  has no groups.
- **The GPT block's channel counts** (`numberOf32BitChannels/16BitChannels`) come from the SVD's
  GPT32n/GPT16n names. The class numbers its channels in one row, so RA2E1's GPT320 and GPT164-169 give
  4 and 6, as Renode's file has them.
- **A reading fault fixed on the way.** Hex ranges (`[0x00-0x07]`, as the RA files write them) were read
  as one named output, by both the generator and the scorer.

**Result.**
- RA interrupt-controller links wrong: 581 → 13.
- Links right: 42/330 → 78/330.
- No losses; all 21 chips load.
- **What is left.** All 13 are on RA6M5's GPT:
  - "PC" outputs that no other example links, so nothing can be learned for them;
  - outputs that Renode's file wires to event numbers FSP's RA6M5 table does not have.

## 2. Timer ↔ GPIO pins (`gen/pinlinks.py`)

Renode's STM32 files wire each timer channel to the pins that carry it, with the AF number:
`timer2: 0 -> gpioPortA#00@01 | gpioPortA#05@01`. They also wire each such pin back to the timer's input
(`gpioPortA: 0 -> timer2@00`). The generator wrote none of these.

**Source.** ST's pin table per peripheral, from embassy-rs/stm32-data-generated (`pins: {pin, signal, af}`),
which `stdata.py` already reads. The union over the parts an SVD stands for is used. A (pin, signal) whose AF
differs between parts is left out.

**The rule.** No signal is named in the code.
- **Which signals an output carries.** Signal s belongs to output k when every example timer that has s
  lists at least one of its pins on output k. At least two chips must show it.
  - The result: output k carries CH(k+1) and CH(k+1)N, the same for inputs.
  - TIM2's ETR shares CH1's pins, but TIM3's ETR pin PD2 is on no output, so ETR is no output's.
  - An example's file may list fewer pins than ST's table: the file is for one package, the SVD for a line.
- **The number after `@`, per GPIO class.** The reading at least 90% of its links agree on: the AF number
  (STM32_GPIOPort) or the timer's number (STM32F1GPIOPort, which remaps through AFIO).
- **Skipped examples.** An example whose links mostly fit no signal of its own table teaches nothing:
  - WBA52, whose pair uses a U5 SVD;
  - F103 has only one F1 example, so nothing cross-checks it, and a leave-one-out F103 has none at all.
- **Writing it out.** An output that a range already drives (`[0-15] -> exti`) goes in a second entry for the
  block, as Renode's files write pin links. Renode refuses the same output twice in one entry.

**Result.**
- Wrong pin links: 1364 → 260. Links right: 78/330 → 144/337. The count judged rises because blocks that
  Renode's file leaves without pin links now have ours.
- **New links on 17 blocks where Renode's file has none** (F777, F0 timer2, G0 timer4/15, L552 timer8/15/16/17;
  WBA52 ports from U5's table). They count as "not comparable", and each is in `losses.tsv`.
  - Spot checks against ST's datasheets: G0 PA2 AF5 is TIM15_CH1, and L552 PA5 AF3 is TIM8_CH1N.
- All 21 chips load. G431, C011 and the six families still pass the firmware check.
- **What is left:**
  - F103: 112 (one F1 example);
  - WBA52: 122 (the pairing fault);
  - L552: 16, F0: 8, L071: 2 (links in Renode's files that ST's table does not support; not looked into
    one by one).

## Not done: DMA requests (136)

I tried this the same way (signals per output, from ST's `dma_channels`), and dropped it:
- **Few outputs learned.** Each family's DMA request outputs have their own names (F103's `DMARequest`,
  F0's `ReceiveDmaRequest`, F0's `IRQ`). Few outputs have two example chips, so 6 of 23 were learned.
- **F4-type DMA.** Its stream/channel numbering gave no consistent mapping.
- **DMAMUX chips** (L552, H7, G0) name a request number instead of a channel and need their own rule.

DMA is near the bottom of the firmware ranking, so it is left for later.

## Totals (leave-one-out, Renode 1.17.1)

| | checkpoint 10 | after RA events | after pins |
|---|---|---|---|
| links right | 42/330 | 78/330 | 144/337 |
| blocks wrong, ours | 261 | 225 | 101 |
| links wrong, ours | 2142 | 1574 | 470 |
| found / classes / exact | 658 / 593 / 554 | same | same |
| unexplained losses | 0 | 0 | 0 |

## Reproduce

```
# Renesas event tables (not committed): FSP at the commit above
for m in ra2e1 ra4m1 ra6m5; do curl -sSfL -o modelgen/dl/fsp-elc/$m.h \
  https://raw.githubusercontent.com/renesas/fsp/d685696e94ce5f0ab26969db7e7a66201457e23a/ra/fsp/src/bsp/mcu/$m/bsp_elc.h; done
EVAL_AGAINST=<previous eval.json> EVAL_JOBS=8 python3 -I gen/evaluate.py <renode> dl/svd gen/pairs.tsv out.json
python3 -I gen/linksplit.py out.json <renode> dl/svd gen/pairs.tsv split.json
python3 -I gen/loadcheck.py <renode> gen/pairs.tsv <dir>
```

# Wrong links that are ours, by cause (2026-12-22, branch modelgen-accuracy)

**What was asked.**
- Take the wrong links that are ours (261 blocks at checkpoint 10). Group them by cause, not by block.
- Rank the causes by what ordinary firmware uses first: clocks, GPIO, UART, SPI, I2C, timers, ADC, DMA, EXTI.
- Fix the top causes at the root, and check after each fix that no family gets worse.

**Where measured.**
- Renode 1.17.1 portable, `gen/pairs.tsv`, leave-one-out over the 21 shipped chips.
- `gen/linksplit.py` gives each wrong link its kind and cause.
- "Gets worse" was checked with evaluate's loss check (`EVAL_AGAINST` the previous step). That check is per
  block and per flag: it cannot see more wrong links inside a block that was already wrong. The per-chip link
  counts below were checked afterwards, at the checkpoint 11 audit, and one family did get worse (WBA52, F777,
  in section 2).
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
The generator copied the example chip's numbers. RA4M1's I2C0 receive went to event 0x27 (RA2E1's) instead of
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
- **Skipped examples.**
  - An example whose links mostly fit no signal of its own table teaches nothing: WBA52, whose pair uses a
    U5 SVD.
  - F103 fits, but a learned rule needs two chips and F103 is the only F1 example (STM32F1GPIOPort); a
    leave-one-out F103 has none at all.
- **A pin ST's table gives no AF number** (F1's, and C531's PA15 TIM2_CH1) gets no link on an AF-numbered
  port; the repl's notes list such pins. (Before the checkpoint 11 audit such pins were written `@None`, which
  made C531 drop five timers and three ports at load.)
- **Writing it out.** An output that a range already drives (`[0-15] -> exti`) goes in a second entry for the
  block, as Renode's files write pin links. Renode refuses the same output twice in one entry.

**Result.**
- Wrong pin links: 1364 → 260. Links right: 78/330 → 144/337.
  - The scoring rule did not change between the two numbers (evaluate.py, linksplit.py and pairs.tsv are
    untouched). The 7 more blocks judged are F0 timer2, G0 timer4/15 and L552 timer8/15/16/17: Renode's file
    gives them no links and ours now has pin links, so the strict score judges them, and scores all 7 wrong.
- **Links nothing can check:** the step added 352 links that linksplit calls "not comparable", on 57 blocks
  (139 → 491 links). Renode's file has no counterpart for them. 17 of those blocks were right before and are
  now wrong in the strict score (F777's 8 ports, F0 timer2, G0 timer4/15, L552 timer8/15/16/17, WBA52 ports
  from U5's table); those are the ones in `losses.tsv`.
  - Spot checks against ST's datasheets: G0 PA2 AF5 is TIM15_CH1, and L552 PA5 AF3 is TIM8_CH1N.
- **Families that got worse:**
  - WBA52: wrong links that are ours rose 68 → 122, and links right fell 2/10 → 0/10. Its pair uses a U5 SVD,
    so its pin links come from U5's pin table.
  - F777: links right fell 12/12 → 4/12 (the 8 GPIO ports): Renode's F777 file has no pin links there, ours
    has ST's.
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
| links not comparable | 139 | 139 | 491 |
| found / classes / exact | 658 / 593 / 554 | same | same |
| unexplained losses | 0 | 0 | 0 |

## What "101" counts, and what a better block module could fix

Two different counts in this work are both 101:
- **Blocks with a wrong link that is ours:** 101 blocks, 470 links (`linksplit`, after the pin step).
  - These are links between blocks: timer to pin (260), DMA request (136), a peripheral's EXTI wake-up line
    (45), RA6M5's GPT to ICU (13), H7 port K select (8), SiFive PLIC (6), other (2).
  - None of them is a block's behaviour. A module that models a block better (the ADC proof) fixes none of
    them; only wiring rules or tables do.
- **Blocks whose interrupt lines differ from Renode's file:** 658 found − 557 with matching lines = 101.
  - 49 are STM32 blocks where ours matches ST's own interrupt table and Renode's file does not. The generator
    reads that table (`stdata.apply`), so ours follows ST and is scored wrong against Renode.
  - 7 STM32 blocks match neither ST's table nor Renode's file: L552 rtc and fdcan1, H7 exti, rtc and hsem, L151
    exti and rtc. For fdcan1 Renode agrees with ST, so ours is wrong. For the other 6, all three differ.
  - 16 STM32 blocks have no ST judgement (ST's table does not cover them): WBA52 14, F746 1, F777 1.
  - 29 are on other makers' chips.
  - Interrupt lines are wiring too, so a block module fixes none of these either. In 20 of the 101 the block
    also has a different class from Renode's; a different class does not change the line numbers.

**Which scores could the generator read the reference for?**
- The comparison with Renode's files: the generator never reads a chip's own Renode file when building that
  chip (leave-one-out).
- The ST interrupt score (`irq_st_ok`): not independent. `chip_svd()` applies ST's tables whenever they are
  present, so ours agrees with ST by construction wherever ST covers the block.
- The pin links come from ST's pin table, so they too agree with ST by construction. Only the 2 datasheet
  spot checks above are independent.
- The firmware check is written to the reference manuals, but it is not independent of the generator's
  inputs: its addresses, interrupt numbers, register offsets and clock bits come from the same SVD.

**"0 unexplained losses" means:** every loss is listed in `gen/losses.tsv`, which has 54 entries:
- 28 are explained from ST's tables and not checked further;
- 21 were checked against a reference manual, a firmware run or Renode itself;
- 5 are our own guesses: a value copied from another chip, which the generated repl says.

## Reproduce

```
# Renesas event tables (not committed): FSP at the commit above
for m in ra2e1 ra4m1 ra6m5; do curl -sSfL -o modelgen/dl/fsp-elc/$m.h \
  https://raw.githubusercontent.com/renesas/fsp/d685696e94ce5f0ab26969db7e7a66201457e23a/ra/fsp/src/bsp/mcu/$m/bsp_elc.h; done
EVAL_AGAINST=<previous eval.json> EVAL_JOBS=8 python3 -I gen/evaluate.py <renode> dl/svd gen/pairs.tsv out.json
python3 -I gen/linksplit.py out.json <renode> dl/svd gen/pairs.tsv split.json
python3 -I gen/loadcheck.py <renode> gen/pairs.tsv <dir>
```

## Wiring step 2 (after the ADC proof)

The parent session asked for this step: the wrong-link blocks, the interrupt-line blocks that match neither ST
nor Renode, WBA52 and F777, and a loss check that sees link-level losses. Each commit was measured the same way:
Renode 1.17.1, leave-one-out over the 21 chips.

| commit | what | links right | wrong links that are ours (blocks / links) |
|---|---|---|---|
| checkpoint 12 | | 144/337 | 101 / 470 |
| a3fe4a1 | WBA52 paired with its own SVD; link-level loss check | 151/336 | 96 / 350 |
| 600e9bf | F103 timer pin links | 156/337 | 85 / 238 |
| 2245d40 | DMAMUX -> DMA from the example's order (replaced, below) | 157/337 | 84 / 238 |
| this commit | DMA requests and DMAMUX -> DMA from ST's DMA table | 159/407 | 79 / 220 |

The judged count rises from 337 to 407 in the last row: 70 blocks get DMA links from ST's table where Renode's
file wires none. Neither file judges the other's on those blocks (linksplit: not comparable).

**WBA52's pairing.** pairs.tsv is normally written by `gen/pair.py <renode> <samples.json>`. a3fe4a1 changed
one row by hand: stm32wba52 -> `dl\cmsis-svd-stm32\stm32wba5\STM32WBA52.svd` (ST's own SVDs, modm-io's
copy, added to gen/sources.json as a vendor mirror). Before, the row used a U5 SVD. A full rerun of pair.py
would also add 7 pairs and move H7 to STM32H753x. That would change the leave-one-out set and every other
number, so it is left as a separate step. To get the same file, rerun pair.py with the cmsis-svd-stm32 files
listed in samples.json, then keep only the WBA52 row of its output.

**Correction to 2245d40.** It claimed that G431 `[6-11] -> dma2@[1-6]` matched RM0440 p.420. The audit and
the sources show three faults:
- It numbered the DMAMUX's outputs by channel. Renode's STM32_DMAMUX numbers them by register slot: CxCR at
  4·x, STM32_DMAMUX.cs. On G431 (category 2), DMAMUX channels 6–11 sit in slots 8–13. RM0440 p.424 note a
  says so, and G431's CMSIS header puts `DMAMUX1_Channel6_BASE` at +0x20. So DMA2 channel 1 is output 8.
  Firmware writing DMAMUX1_Channel6 configures Renode's channel 8, which 2245d40 left unwired. The ADC tests
  did not see this: the ADC uses DMA1.
- H7's DMAMUX2 copied DMAMUX1's links to DMA1 and DMA2. It drives the BDMA (RM0433). Renode's file has no
  dmamux2, so no check saw it.
- The channel counts it filled by came from a property that counts interrupt outputs.

All three are replaced by ST's data. The core's `dma_channels` list gives each DMA channel's DMAMUX and mux
output (dmalinks.st_mux). Results: G431 `0-5 -> dma1@1-6`, `8-13 -> dma2@1-6`; C011 `0-2 -> dma@1-3`; H7
DMAMUX1 -> DMA1 and DMA2 `@0-7`, DMAMUX2 -> BDMA. The order-filling code is gone (svdrepl.py is back to
600e9bf's, plus the call to dmalinks).

**DMA requests (dmalinks.py).** ST's table gives each peripheral signal's DMA channel, or its DMAMUX request
number. The examples teach which signals each output carries, and how each DMA class numbers its inputs:
STM32G0DMA from 1; STM32DMA, STM32LDMA and STM32_DMAMUX from 0. Each number matches the class's OnGPIO.

Only outputs that every example wires to DMA blocks alone are used. Renode's F0 file also sends the USART's IRQ
and the timers' interrupt outputs to the DMA. Spread to other chips, that would start a transfer on every
interrupt, DMA enabled or not. So timers get no DMA links. F0's copied timer-interrupt links give way, which is
a loss (F0 timer6 and timer7) recorded in losses.tsv.

Learned outputs: UART DMARequest (RX, TX), USART ReceiveDmaRequest (RX), SPI DMAReceive/DMASend, I2C
RxDMARequest/TxDMARequest and DmaReceive. A USART's TX request has no output of its own in Renode's USART
class, so it is not wired.

Spot checks against the manuals:
- F4 USART1 on DMA2 streams 2 and 5 (RX) and 7 (TX); SPI1 on streams 0 and 2 (RX), 3 and 5 (TX). RM0090
  Table 43.
- L0 USART1 RX on channels 3 and 5.
- H7 USART1 RX on DMAMUX request 41.

Renode's STM32DMA ignores the stream's channel-select field (STM32DMA.cs: any request on a stream starts it).
So on F4/F7, every request ST lists for a stream reaches it, as on the hardware, where each peripheral's own
DMA-enable bit gates its request. That holds only where Renode's peripheral classes do the same.

**Not verified:** no firmware test runs a peripheral's DMA transfer on a generated model. The ADC tests run
DMAMUX -> DMA1 on G431 and C011 only.

**Loss check.** linksplit's LINKS_AGAINST now flags any wrong link, ours or not comparable, that the earlier
run lacked. That covers swaps at the same count and moves out of "renode wrong". With EVAL_BEFORE, it also
flags a chip whose links right fell, or a chip that is gone.

Run against 600e9bf, the new check found F103's 24 new not-comparable pin links (TIM5, TIM8, TIM12). Renode's
file wires none of those timers' pins. The old check had missed them, and they are now in losses.tsv. A block
listed twice in losses.tsv now keeps both reasons.

Reproduce:
```
EVAL_AGAINST=<previous eval.json> EVAL_JOBS=8 python3 -I gen/evaluate.py <renode> dl/svd gen/pairs.tsv out.json
EVAL_BEFORE=<previous eval.json> LINKS_AGAINST=<previous split.json> \
  python3 -I gen/linksplit.py out.json <renode> dl/svd gen/pairs.tsv split.json
```

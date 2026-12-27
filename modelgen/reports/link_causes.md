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
  4·x, STM32_DMAMUX.cs. On G431 (category 2), DMAMUX channels 6–11 sit in slots 8–13. RM0440 p.429 note a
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

Renode's STM32DMA has no channel-select field (STM32DMA.cs: any request on a stream starts it). On F4/F7 the
generator writes every stream ST lists for a request, so firmware may pick either one. The hardware differs
there: a stream takes only the request its CHSEL selects. In Renode, one peripheral's request also starts
another stream that firmware has set up for a different peripheral, when both have DMA enabled at once. One
example: I2C1 RX on stream 0 while USART2 RX uses stream 5, which also serves I2C1 RX. Renode's own F4 file
avoids this by wiring one stream (spi2 -> dma1@3), at the cost of the other. The same goes for STM32_UART's
DMARequest: the examples show it carrying RX and TX, so it goes to the TX channel too. Renode's class raises it
only on reception (DMAT is a tagged flag), so a received byte also starts the TX channel when that channel is
enabled. Neither case is checked.

**Firmware check (fw/dma.c, fw/dma_run.py).** USART1 receives "DMA!" by DMA into RAM, with the DMA's
transfer-complete interrupt. Every number in the firmware comes from the reference manual, cited per chip in
dma_run.py, and none from ST's stm32-data table that the generator reads. A pass needs the buffer to hold
"DMA!", exactly one TC interrupt, and the count register at 0. Each model also runs with a planted fault: USART1's
receive request moves off every input it was wired to, onto the next free DMA input or DMAMUX request. That
planted run must boot and fail.

| model | kind | result | planted fault |
|---|---|---|---|
| F4 (generated, leave-one-out) | fixed streams, DMA2 stream 2 | pass | caught |
| L071 (generated, leave-one-out) | fixed channels + CSELR, channel 3 | pass | caught |
| G431 (family model) | DMAMUX with the slot gap: DMA2 ch1 = slot 8 | pass | caught |
| C011 (family model) | DMAMUX, DMA1 ch1 | pass | caught |
| F103 (generated, leave-one-out) | fixed channels, channel 5 | **fail**: no link | n/a |
| F103, Renode's own file (control) | | pass | caught |
| G431 with 2245d40's numbering (`[6-11] -> dma2`) | | **fail** (empty buffer) | |

F103 fails because its USART class's DMA output (STM32_UART DMARequest) is learned only from F103's own file,
which leave-one-out removes. H7 is not run: its generated EXTI and DMA need more than this step gives
(below). Transmit by DMA cannot be checked: Renode's USART classes raise a DMA request only on reception.

The first planted fault moved each request up by one. On Renode's F103 file, which wires the RX request to two
channels (`@4|@5`), the shifted set (`@5|@6`) still held channel 5, so the plant passed. The plant now moves
off the whole set.

**What the check does not show** (from the audit):
- Renode checks neither CHSEL (STM32DMA) nor CSELR (a placeholder register in STM32G0DMA). So the L071 row
  tests the channel, not the request select.
- The planted fault moves the request off every right input. It cannot catch an extra wrong link: F4 USART1 is
  also wired to stream 7, the TX stream (the STM32_UART hazard above).
- The leave-one-out models are hybrids: Renode's core with generated peripherals. The audit regenerated F4 and
  L071 with the final code, and USART1's DMA links are unchanged.
- The F4 model is an F469. dma_run.py cites RM0090 (F407), whose numbers are the same.

**ST's parts disagree.** Where the parts an SVD stands for give a block different DMA channels, no DMA links
are written for it, and a note says so. Before, such a block kept its copied links, with no note. On this data
the only such block is the L0x3 DAC, and its output is unchanged. Counting the evidence by (channels, listed)
observations, and dropping the "tied" logic, changes no learned signal in any leave-one-out run.

## Wiring step 2: EXTI lines of peripherals (`gen/extilines.py`)

Renode's STM32 files wire some peripherals into the EXTI as well as the NVIC: the line each chip's wakeup or
event signal takes. For example, H7 `usart1: IRQ -> exti@26` ("26 USART1 wakeup", RM0433 Table 150) and
`rtc: AlarmIRQ -> exti@17`. On the F/L/G parts, the RTC alarm reaches the NVIC only through its EXTI line.
Neither the SVD nor ST's stm32-data has these lines. Each reference manual does, as a table ("EXTI line
connections", "EXTI Event input mapping") or as a list ("EXTI line 17 is connected to the RTC Alarm event").

extilines.py reads the manual that ST's stm32-data names for the chip. It uses the text of the st.com PDF,
`pdftotext -layout`, under dl/manuals/<document id>.txt, which is not committed (Reproduce, below). It names
no chip or peripheral. From the examples it learns, for each class and output, the role words of the line it
goes to: "wakeup", "alarm", "wakeup timer". A role counts when two different rows show it and no row of that
role goes to another output of the class. All 43 example links into an EXTI agree with their manual's table.

Learned: USART IRQ = wakeup, I2C EventInterrupt = wakeup, RTC AlarmIRQ = alarm, RTC WakeupIRQ = wakeup timer,
LPTIM = wakeup. On a generated chip, each table row that names one of its blocks (by ST's name for the block's
address) with a learned role gets that link. A row that names the block alone ("LPTIM1"), as its only row,
gets the class's single learned output when the class has one. "USART 1" (RM0367) is read as USART1. Copied
links into the EXTI give way where the table gives the line to another block: G0's `rtc -> exti@19`, copied
onto L552, whose RM0438 gives line 19 to TAMP.

Manuals: RM0008 (F103), RM0038 (L151), RM0091 (F0), RM0367 (L0x3), RM0385 (F745), RM0386 (F469), RM0399
(H745), RM0410 (F765), RM0433 (H7, read for the table only), RM0438 (L552), RM0444 (G0). WBA52 lists none.

**The L151 and H7 EXTI drove no NVIC line.** Both were built from Renode's class catalogue, with no file
example. The rule that reads "EXTI9_5 -> outputs 5-9" from the SVD's interrupt names ran only when the
example showed numbered outputs. It now also runs when another example of the same class shows them. L151's
EXTI now drives lines 6-10, 23 and 40, as in Renode's file. Line 20 -> NVIC 3 (the RTC wakeup) is not yet
produced. H7's STM32H7_EXTI has no example of its class anywhere, and the catalogue records only named
outputs, so it stays unwired. A GPIO interrupt never reaches the CPU on a generated H7, and that is reported
in the model's notes.

**Checks on the final code:** 21 chips load (17 did on a first try: SAM E70's TC and G0/L552's LPTIM, fixed
below), the 27 family models load and their firmware output is identical to checkpoint 12's, the DMA firmware
gives the table above, the ADC tests pass (G431 48/48, C011 55/55), and the 22 module tests pass.

Two load failures found on the way, both fixed: borrowing numbered outputs from other examples turned SAM E70's
TC1 (SVD names TC3-TC5) into outputs 3-5, which the class lacks, so borrowed numbers must fall within the
outputs the class's examples show. And Renode's unnamed output (`-> exti@29` on an LPTIM) is the IRQ output, so
a link learned for it joins the block's IRQ entry.

L151's catalogue-built EXTI also needs a line count. It takes the manual's highest EXTI line + 1, which equals
Renode's numberOfOutputLines on 6 of the 9 examples (F103 is one more, G0 three more, F4 one fewer). The rule
applies where the block has no count, or has one copied from another chip that is too small for the chip's own
lines. The audit found F0's EXTI with F103's 19 while the new links go to 23-28; it now has 32, as in Renode's
file.

The audit also found that the borrowed numbered outputs half-wired SAM E70's TC0, a block Renode's file lacks:
it got `[1-2] -> nvic@[24, 25]`, with its own channel 0 missing. Borrowed outputs must now be the whole set an
example of the class shows, and SAM E70's TC blocks are back to HEAD's (unwired).

**Results** against e5e5c0d plus the DMA revision: links right 159/407 -> 160/410; wrong links that are ours,
blocks 79 -> 63 and links 220 -> 203. The EXTI cause went from 45 to 28 wrong links of ours. 0 unexplained
losses. The new not-comparable links are recorded in losses.tsv with their manual line, for example F4/F7
`rtc AlarmIRQ -> exti@17`, which Renode's F4/F7 files leave out (they wire the alarm straight to NVIC 41).

The 28 that remain are ours:
- H7 (18): BDMA lines 66-73, ADC3 75, LPTIM1-5, LPUART1 64, I2C4 62/63, and RTC WakeupIRQ 19. Their rows
  name no role learned from other chips ("BDMA CH0 interrupt"), the generated block has another class than
  the examples that teach the role (H7's LPTIMs), or the output is shown only in H7's file (WakeupIRQ).
- G0 and L071 i2c1 (EventInterrupt -> 23): the generator picks Renode's F1 I2C class there, while Renode uses
  STM32F7_I2C. That is a class choice, cause 3 below.
- G0 rtc (19), L071 rtc WakeupIRQ (20), L071 pwr (16): the role is learned only from the chip left out, or
  the row names the block without a role and the class has more than one output.
- L071 lptim1 (29): the role is learned in that run, but the generated L071 lptim is a Python peripheral
  copied from F746, not STM32L0_LpTimer.
- L151 rtc: Renode's file sends the RTC's one IRQ to line 20 (wakeup). Ours sends AlarmIRQ to 17, the line
  RM0038 gives the alarm.
- L552 rtc: Renode's file wires `-> exti@17` for its STM32L_RTC class. Ours, an STM32F4_RTC, has no role for
  RM0438's bare "RTC" row.

**What these links did at this step (corrected in the next step).** Every generated EXTI routed only lines
0-15 to the NVIC. That sentence first said a link into line 17 or 25 "raises no interrupt"; that was imprecise.
Almost every such peripheral also had its own direct NVIC link (F4/F7/L151 RTC alarm -> nvic@41), so the
interrupt did arrive, but around the EXTI: its mask and pending bit had no effect. The next section routes
these lines through the EXTI.

Other limits:
- The parser cuts "EXTI line N is connected to ..." at "(", which drops RM0091's "available only on
  F07x/F09x" and RM0008's connectivity-line-only line 19. That is right for the F091 example, but a line may
  be written for a part that lacks it. RM0444's table has no per-part column at all.
- The table scan can read rows of the next table ("0 No"). These are harmless today, since no block is named,
  but they can raise the highest line used for the line count.
- The EXTI block is found by ST's name prefix "EXTI".

**Not verified:** no firmware test runs an interrupt through a generated peripheral -> EXTI link.

## Wiring step 2: interrupt-line blocks matching neither ST nor Renode

| block | ours | ST | Renode | cause |
|---|---|---|---|---|
| L552 fdcan1 | none | 39, 40 | 39, 40 | class: the generator picks CAN.STMCAN (bxCAN), not STM32_FDCAN, so no output fits |
| L552 rtc | 2 | 3 | none | RM0438: NVIC 2 is RTC and 3 is RTC_S (secure); ST's data maps the block to the secure line |
| H7 exti | none | 6-10, 23, 40 | many | no example of STM32H7_EXTI (above) |
| H7 rtc | 41 | 2, 3, 41 | none (via the EXTI) | TAMP_STAMP and RTC_WKUP: WakeupIRQ is learned only from H7's file |
| H7 hsem | 125, 126 | 126 | none | ST lists both lines in each core's NVIC and gives the CM4's HSEM signal to 126 (HSEM2); Renode's class has one output, so ours drives both |
| L151 exti | 6-10, 23, 40 | same | also 3 | fixed above except line 20 -> 3 |
| L151 rtc | 41 | 2, 3, 41 | none (via EXTI 20) | as H7 rtc |

**F777 and WBA52 now.** F777 has no wrong link of ours left: its 129 are not comparable (85 GPIO pin links and
43 DMA links Renode's file does not wire, and 1 EXTI line). WBA52 has 2, a pin link between PB7 and TIM1 CH3
that Renode's file wires and ST's pin table does not give.

**Other makers' 29 interrupt-line blocks.** None is changed in this step (SAM E70's TC blocks, which Renode's
file lacks, were changed by mistake and are restored). Four kinds:
- Ours wires the line the SVD gives and Renode's file wires none (19): FE310 uart0/uart1, i.MX RT1064 trng,
  gpio1-9, flex_spi/flex_spi2, lpspi1-4; SAM4S spi. Ours follows the maker's data here.
- Renode wires a line and ours none (5): RT1064 gpTimer1 (different class) and pwm2; SAM4S tc0_1_2 and
  tc3_4_5 (one block for three timer channels, each with its own line) and rstc.
- Different line sets on a block with several lines (5): RT1064 enet/enet2 (Renode 114 x4 + 115, ours 115),
  K6xF uart0 (Renode 31, ours 30-32: status, error, LON) and eth, SAM E70 gem (Renode 39, ours 39 plus the
  queue lines).
- These are judged against Renode's file only: no maker's table here is read independently of the SVD.

Only L151's EXTI is fixed here. The others need a class choice (fdcan1), an output only one chip's file
shows (rtc WakeupIRQ), or a per-core rule (hsem).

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

**Reproduce (wiring step 2).** The manuals are not committed. For each document id that ST's stm32-data
names (`docs`, type reference_manual), download `https://www.st.com/resource/en/reference_manual/<id>.pdf`
and run `pdftotext -layout <id>.pdf dl/manuals/<id>.txt`. The DMA firmware check:
```
RENODE=<renode>/renode python3 -I fw/dma_run.py <out> stm32f4=<lc>/stm32f4.hybrid.repl \
  stm32l071=<lc>/stm32l071.hybrid.repl stm32f103=<lc>/stm32f103.hybrid.repl \
  stm32g431=<famall>/stm32g431.repl stm32c011=<famall>/stm32c011.repl
```

## Faults that stop ordinary firmware (the step after wiring step 2)

Five faults, each with a firmware check written to the reference manual that fails on the models before the
fix, and a planted fault the check must catch. "Before" is commit 98ccc97's code (w11); "after" is this
commit's.

| fault | fix | check | before | after | planted |
|---|---|---|---|---|---|
| 1. H7: a GPIO interrupt never reaches the CPU | STM32H7_EXTI's outputs from the SVD's line names (`svdrepl._build`, Renode's INumberedGPIOOutput classes in `classes.json`) | fw/irq_run.py stm32h7 | fail | pass | caught |
| 2. EXTI lines above 15 go around the EXTI | `extilines.route` | fw/rtc_run.py (RTC alarm through EXTI 17) | F4, H7 fail | pass | caught |
| 3. SysTick at Renode's default 419 MHz | reset clock from the manual (`gen/resetclock.py`, `reset_clocks.json`); RCC classes linked to the NVIC | fw/tick_run.py | 6 of 8 families fail | 8 of 8 pass | caught |
| 4. L151 (and 6 more families) have no RCC | our `TracewrightReadyRcc`, arguments from the SVD's fields (`gen/readyrcc.py`) | fw/rcc_run.py | fail | pass | caught |
| 5. Generated F103's USART has no DMA link | DMA outputs no example shows: signals from the output's name (`dmalinks.by_name`) | fw/dma_run.py stm32f103 | fail | pass | caught |

**1. H7 GPIO interrupt.** The leave-one-out H7 had no example of STM32H7_EXTI, so its outputs were left
unwired. The catalogue now records which classes have numbered outputs (Renode's INumberedGPIOOutput, 108 of
837). For such a class from the library, the SVD's interrupt names give the outputs (EXTI0..EXTI4, EXTI9_5,
EXTI15_10) when they form a whole set 0..n on a block with no instance number. The audit (below) found the
rule also wired i.MX RT1064's PWM1-4 (PWM1_0..3), whose Renode outputs are not its submodules; the "no instance
number" condition was added for that. fw/irq.c's H7 variant uses RM0433's EXTI registers (CPUIMR1 0x80,
RTSR1 0x00, CPUPR1 0x88) and lines EXTI0-2 on NVIC 6-8 (Table 147). Renode's own H7 file passes too.

**2. EXTI lines above 15.** The wiring-step text said these links "raise no interrupt"; that was imprecise
(corrected above). Almost every peripheral with such a link also had its own NVIC link, so the interrupt
arrived, but around the EXTI: masking the line or reading its pending bit did nothing. `extilines.route` now
takes a link from output c into one configurable EXTI line L (one with a pending bit in the SVD), where c also
drives exactly one NVIC line N and the EXTI has no output L yet. It moves the NVIC link to the EXTI's output L
only when the manual's vector table row for N names the EXTI (the row ending in N's vector address 0x40 + 4N,
with its wrapped description: "PVD through EXTI line detection"; H7's signal exti_rtc_al). Otherwise it leaves
the link and says so in the model's notes. The audit found the first version moving L0's pwr onto NVIC 21,
I2C3's line, where an older fault had wired it (RM0367 Table 55 gives PVD position 1); that is now refused.
G431's RTC alarm also stays direct: RM0440's row 41 says only "RTC alarms interrupts", though its EXTI table
gives line 17.
Examples: F4/F7/L151/H7 RTC AlarmIRQ -> exti@17 -> nvic@41 (RM0090 Table 62/63, "RTC Alarms (A and B)
through EXTI line"), and F103/F4 PVD -> exti@16 -> nvic@1 ("PVD through EXTI line detection").
fw/rtc.c is HAL's alarm setup. In phase A, line 17 is masked: two alarms are polled and no interrupt may
come. In phase B the line is unmasked: an interrupt comes, with PR bit 17 set.

| model | alarm polled | no interrupt while masked | interrupt with PR17 | planted (rtc -> exti@18) |
|---|---|---|---|---|
| Renode's H7 file | pass | pass | pass | caught |
| Renode's F4 file | fail | fail | fail | n/a (no EXTI link) |
| generated F4, H7 before | fail (6 interrupts while masked) | fail | fail | already failing |
| generated F4, H7 after | pass | pass | pass | caught |

Renode's own F4 file has the fault, so the F4/F7 rows in losses.tsv move away from Renode's file on purpose.
Only F4 and H7 are checked by firmware. Among the 27 family models the rule moves: RTC alarm on F205, F407, F745, H743, L151 (line 17 -> NVIC 41), L476 (line 18 -> 41) and F091 (line 17 -> NVIC 2); PVD on F205, F103, L151 (line 16 -> NVIC 1). It refuses F303 and G431's RTC alarm (rows naming no EXTI) and L0x3's PVD (on NVIC 21). The moved links on chips other than F4 and H7 are not verified.

**3. SysTick.** Renode's NVIC counts SysTick at its systickFrequency, or 419,430,400 Hz when none is given
(`nvic Frequency` on a bare NVIC). Generated models gave none, so HAL_Delay(1000) on a 16 MHz F4 lasted 38 ms.
Renode's own F4 file sets 72 MHz, which is not RM0090's reset clock either.
- The reset core clock comes from the chip's reference manual. `reset_clocks.json` holds, per manual, the
  value and the manual's own sentences. `resetclock.py` uses a value only if every quoted sentence is found
  in that manual's text, and writes the quotes as a comment above the NVIC.
- 21 manuals are covered, giving 18 of the 27 family chips. C011 has its manual named in familychips.json,
  since ST's data names none for C0.
- The other 9 (U073, C531, H562, H7R, N657, U375, WB05, WBA52, WL33: ST's data names no manual for them)
  get a comment that the frequency is not set.
- Three RCC classes take the NVIC and set its frequency as the firmware changes clocks: STM32L0_RCC
  `systick`, STM32H7_RCC and STM32WBA_RCC `nvic`. The catalogue now records constructor parameters whose type
  the NVIC implements and whose name is `nvic` or `systick`; the generator links them to the core's NVIC.
  Leave-one-out models had lost the link, because only the chip's own file showed it.
- The same rule marks 4 other classes: CortexM (already given `nvic`), RenesasRA_ICU, MAX32650_GCR and
  RenesasDA_Watchdog. Their link to the NVIC is not verified by any check here.
- What the check proves: the firmware's clock and the model's systickFrequency come from the same manual
  value, so the check shows the value reaches the model and SysTick counts it. That the value is right rests
  on the quote check against the manual's text (the audit re-read six of them in context).

fw/tick.c sets SysTick as HAL_InitTick does (LOAD = SystemCoreClock / 1000 - 1, processor clock) and counts
interrupts over 50 ms and 300 ms of emulated time. On L0 and H7 it also changes the clock half-way, as the
manual describes (L0 MSIRANGE to range 6, 4.194 MHz; H7 D1CPRE /2, 32 MHz), reloads, and counts again.

| family model | before | after | planted |
|---|---|---|---|
| F407, F745, F103, G431, C011, L151 | fail (26x to 200x too many ticks) | pass | systickFrequency doubled: caught |
| L0x3, H743 | pass (the full-library build copies the RCC's NVIC link) | pass | RCC's NVIC link removed: caught |
| L071, H7 leave-one-out hybrids | fail | pass | RCC's NVIC link removed: caught |
| Renode's L071 and H7 files | pass | | RCC link removed: caught |
| Renode's F4 file | fail (72 MHz) | | |

Not verified: on chips whose RCC class does not take the NVIC (F0/F4/G4/L5 classes, our RCC), SysTick stays at
the reset clock after the firmware changes clocks. A program that runs SystemClock_Config then sees wrong
HAL_Delay times on those models.

**4. RCC where no class fits.** No Renode RCC class fits the L1 layout (best: STM32F0_RCC, register-name
similarity 0.32), and Renode's own L151 file has only two Python stubs and a Tag. A left-out RCC meant every HAL clock
wait ran to its timeout, and loops without a timeout hung.
- `TracewrightReadyRcc` (kicad_mcp/data/renode) holds what firmware writes, from the SVD's reset values,
  with two behaviours read off the SVD's field names. A ready flag follows its enable bit in one register
  (X..ON -> X..RDY), and the switch status follows the switch (SW -> SWS, same width). Those bits are
  read-only to firmware.
- It is used only for a left-out block whose fields show at least one ON/RDY pair. Among the family models it
  gives an RCC to L151, C531, H562, U375, WB05, WB55 and WL33.
- N657 keeps its ready flags in a separate RCC_SR and still has no RCC.
- In leave-one-out runs G0 gets it too (its RCC class is learned only from G0's own file).
- In the L151 leave-one-out hybrid the block is cut to CR (`+0x4`), because Renode's file keeps its Python
  stubs at ICSCR and CSR. Only the full generated model (famall) has the whole RCC, and that is what
  rcc_run tests.
- On H562 and U375, `sec_rcc` is a second, separate copy of the registers, not an alias of `rcc`.

fw/rcc.c is an L1 clock setup to RM0038 6.3 (HSI on and ready, SW to HSI and SWS following, LSI, PLL on and
off, HSERDY not writable).

| model | result |
|---|---|
| L151 before (no RCC) | 5 of 7 steps fail (steps 6-7 pass on unmapped memory, vacuously) |
| L151 after | 7 of 7 pass |
| L151 after, planted (HSIRDY no longer follows HSION) | caught |
| Renode's own L151 file (Python stubs at ICSCR/CSR and a Tag at RCC_CR) | SWS, PLLRDY clear and HSERDY fail |

Not verified: clocks are not modelled, so nothing else changes with them. The firmware check covers L1 only.

**5. F103's USART DMA link.** STM32_UART's DMARequest was learned only from F103's own file, so the
leave-one-out F103 had no USART DMA link. `dmalinks.by_name` handles (class, output) pairs that no example
shows wiring and no example shows driving anything else. The catalogue lists the class's outputs; a DMA output
whose name says receive carries RX, one that says send or transmit carries TX, and a class's only DMA output
with neither carries every signal ST's table gives the block. The channels then come from ST's table, as for
learned outputs.
- On F103 this reproduces all 8 request links of Renode's non-timer blocks (USART, I2C, ADC1). Renode's
  file also wires about 14 timer DMA links that the generated F103 still lacks; that is unchanged by this
  step. It adds ADC3 (DMA2 channel 5) and SPI1-3, which ST's table gives (RM0008 Tables 78-79) and Renode's
  file does not wire.
- dma_run: before fails (no link); after passes; the planted move to channels 6/7 is caught.

Not verified by firmware: every by_name link except F103 USART1 RX. That includes F0 ADC and USART4/6/7, F777
ADC1-3, F746 SDMMC1 (listed in losses.tsv), F103 ADC3, H7 SPI `DMARecieve`, I2C `DmaReceive`, USART
`ReceiveDmaRequest`, and ADC common blocks. The model notes list them per chip ("DMA request outputs no example
shows"). Renode's ADC classes' DMA requests are not exercised by any check here. The audit also found that a
lone output with no direction word (H7 CRYP's `OutDMA`) would have carried every signal. It now takes the
block's signal its name holds (OUT), and every signal only when its name holds none.

**Totals after this step** (leave-one-out, Renode 1.17.1, against 98ccc97):

| check | result |
|---|---|
| links right | 168/418 (was 160/410) |
| wrong links that are ours | 53 blocks, 191 links (was 63 / 203) |
| unexplained losses | 0 (evaluate and linksplit) |
| chips load | 21/21 |
| family models load | 27/27 |
| GPIO→EXTI family run | same as before |
| firmware checks on final models | irq, rtc, tick, rcc, dma all pass; every plant caught |
| ADC tests | G431 48/48, C011 55/55 |
| module tests | 22 pass |

**Leave for later (not done in this step).**
- rtc WakeupIRQ is learned only from H7's file (L151's line 20 -> RTC_WKUP).
- H7 hsem drives both cores' lines.
- Secure lines: L552's secure-alias sec_usart* keep a copied `exti@29`, and line 29 is unowned because ST
  names it UART4. The secure `sec_rcc` is a separate copy.
- Other makers' blocks (the 29 above).
- GPDMA (U5, H5, ...) request numbers.
- SysTick after clock changes on chips without an RCC-NVIC link; N657's RCC.

**Reproduce (this step).** Manuals as in wiring step 2. For RM0490 (C0), save the text of
https://www.st.com/resource/en/reference_manual/rm0490-stm32c0x1-advanced-armbased-32bit-mcus-stmicroelectronics.pdf
as dl/manuals/RM0490.txt.
```
python3 -I gen/catalogue.py <renode> --extend           # classes.json: numbered, nvic_params
python3 -I gen/newchip.py <renode> gen/pairs.tsv gen/familychips.json <famall>
python3 -I gen/loadcheck.py <renode> gen/pairs.tsv <lc>
PLANT=1 RENODE=<renode>/renode python3 -I fw/irq_run.py <out> stm32h7=<lc>/stm32h7.hybrid.repl
PLANT=1 RENODE=<renode>/renode python3 -I fw/rtc_run.py <out> stm32f4=<lc>/stm32f4.hybrid.repl stm32h7=<lc>/stm32h7.hybrid.repl
FAMILY_MEMORY=1 PLANT=1 RENODE=<renode>/renode python3 -I fw/tick_run.py <out> stm32f4=<famall>/stm32f407.repl \
  stm32f746=<famall>/stm32f745.repl stm32f103=<famall>/stm32f103.repl stm32g431=<famall>/stm32g431.repl \
  stm32c011=<famall>/stm32c011.repl stm32l151=<famall>/stm32l151.repl stm32l071=<famall>/stm32l0x3.repl \
  stm32h7=<famall>/stm32h743.repl
PLANT=1 RENODE=<renode>/renode python3 -I fw/tick_run.py <out> stm32l071=<lc>/stm32l071.hybrid.repl stm32h7=<lc>/stm32h7.hybrid.repl
FAMILY_MEMORY=1 PLANT=1 RENODE=<renode>/renode python3 -I fw/rcc_run.py <out> stm32l151=<famall>/stm32l151.repl
RENODE=<renode>/renode python3 -I fw/dma_run.py <out> stm32f103=<lc>/stm32f103.hybrid.repl
```

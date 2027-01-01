# STM32L151 and newer STM32s: G0, G4, L4, H5, U5 (2026-12-27, Renode 1.17.1)

One part per family, its model generated from its SVD, with ADC1 built from a recipe (`adc/build.py`). The chip's
other ADCs keep Renode's classes; on H5 and U5 the secure copies of blocks have no DMA requests or interrupts.

**STM32L151 is new development, not a pass of the ADC proof.** The proof ended with L151 as a held-out chip that
needed new module code ([adc_proof.md](adc_proof.md)); that result stands. The code and the recipe were finished
afterwards, with L151's manual open.

## Results

ADC tests are firmware written from ST's reference manuals; for G071, L476 and H562 they were written before any
recipe or model of the chip existed. "Not judged" is a word the manual does not settle. "Renode's class" is the
same firmware on the same generated model with the ADC class the generator picks by itself.

| chip | manual | with the recipe | not judged | with Renode's class |
|---|---|---|---|---|
| STM32L151 | RM0038 | 50 of 50 | 0 | 0 (Renode stops: division by zero) |
| STM32G071 | RM0444 | 69 of 69 | 3 | 30 |
| STM32G431 | RM0440 | 48 of 48 | 3 | see adc_proof.md |
| STM32L476 | RM0351 | 55 of 55 | 4 | 23 |
| STM32H562 | RM0481 | 64 of 64 | 3 | 25 |
| STM32U575 | RM0456 | 55 of 55 | 4 | 16 |

The other chips of the proof still pass on the extended module: F103 35 of 35, F407 39 of 39, C011 55 of 55. ST's
own G4 library run (`adc/hal`) was not repeated.

Interrupts (`fw/family_run.py`: timer, USART receive, button, edge, release, mask, port select): every item that
applies passes on all six chips.

DMA (`fw/dma_run.py`), H562 and U575: USART1 receives four bytes by DMA and sends them back by DMA, with one
interrupt for each transfer. With the receive request moved to another number, both chips fail, as they should.
SPI1 of H562 also sent and received a word by DMA through a loop-back, driven by hand from Renode's monitor.

**One test was changed after its author wrote it.** `u575.c` emptied the ADC's eight-word buffer by reading until
EOC = 0, which the manual does not promise; it now reads eight times, as `h562.c` does with its three. Before
that, 8 of U575's words failed on results left over from the test before (tests/README.md, item 28).

## Do the tests notice a wrong model?

Failing words with a fault planted in the ADC module:

| fault | L151 | G071 | L476 | H562 | U575 |
|---|---|---|---|---|---|
| flag not cleared | 27 | 36 | 28 | 29 | 17 |
| wrong channel order | 5 | 16 | 8 | 12 | 9 |
| calibration never ends | 0 | 48 | 37 | 43 | 36 |
| conversion while off | 0 | 0 | 0 | 0 | 0 |

L151 has no calibration. The manuals forbid a start while the ADC is off, so the firmware doesn't try it; for L151
`tests/test_modelgen_adc.py` does, and catches that fault too.

## What was added

- **ADC module** (`BoardmanAdc.cs`): the ready bit that follows ADON (L1), holding the next conversion until the
  data are read, the data buffer (H5, U5), channel offsets, left shift, discontinuous
  mode's group length, calibration factors kept in a table (U5).
- **`BoardmanGpdma.cs`**, the H5 and U5 DMA. Renode's `DMA.STM32WBA55_GPDMA` copies a whole block when a channel is
  enabled, before the peripheral has data, and one word more than asked. The generator now places ours wherever
  the SVD has this layout, with each channel's interrupt and each request that Renode's classes raise. Renode's USARTs
  and SPIs raise none for sending, so ours reads their registers to see when they are ready.
- **The recipe check** lets a recipe overrule the SVD only at a named place, with a page of the manual, and only
  where the two really differ (`svd_wrong`: L151's sequence length; four reset values of L476). Features a recipe
  does not model are listed in it (`not_modelled`), and the model logs a warning when firmware switches one on.

## What does not work

- **ADC, all chips:** hardware triggers, injected channels, analog watchdogs, oversampling, differential inputs. A start set
  up for a trigger waits for ever, with a warning. Conversions take no realistic time.
- **L151:** the second bank of channels (ADC_CFG), and DELS's fixed delays (2 and up count as no delay).
- ~~U5's I2C~~ works since 2027-01-01: it had been given the class of the F1, copied from Renode's own L552 file (a temperature sensor on
  I2C1 of a generated U575 reads 25 °C). The same held for U375 and WBA52.
- **I2C by DMA on H5:** receiving is wired but was not tested; sending is not wired.
- **U5's ADC and DMA:** channel offset, gain, writing calibration factors back, the second DMA (LPDMA), and PCSEL (a channel
  converts without being selected first).
- **L4:** GPIOx_ASCR (a channel converts without its analog switch).
- **SPI by DMA on U5:** sending works, receiving does not (Renode's class for it raises no request).
- **Speed of a send by DMA:** one burst each microsecond, whatever the baud rate or SPI clock.
- **GPDMA:** triggers, 2D addressing, peripheral flow control, byte exchange, trigger overruns. Timers, DACs and other
  blocks Renode raises no request for never start a transfer.
- **The ADC's one-shot DMA mode** (no request after the last transfer) is not told apart from the circular one.
- **Untested:** clock trees, and every peripheral not named above. Another part of the same family needs its own
  SVD, and its recipe checked against its own manual.
- **STM32L0x3** still has no recipe that fits (its regulator is switched on by hardware).

## Reproduce

```
export RENODE=<renode folder>
python3 -I gen/newchip.py $RENODE gen/pairs.tsv gen/familychips.json <dir> stm32h562
python3 -I adc/run_tests.py h562 recipe <dir>/stm32h562.repl <work dir> 6        # U575: 8
python3 -I adc/run_tests.py h562 today <dir>/stm32h562.repl <work dir> 6
RENODE=$RENODE/renode python3 -I fw/dma_run.py <work dir> stm32h562=<dir>/stm32h562.repl
```

Give a run ten minutes (`RUN_TIMEOUT`, seconds): with a wrong model most waits run to their limit, and a run cut
short counts every word as failed.

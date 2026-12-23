# ADC proof: result

**Stopped by stop rule 3 at the first held-out chip.** The STM32L151 needs a section version that the frozen
module does not have, and rule 3 as written in PLAN.md (3a2133d) allows no held-out chip to need new module
code. Rule 1 (more than 1 of 4) was not reached. The audit pointed out that rules 1 and 3 disagree; the result
is counted against both as written. Following the rules, the other three held-out chips (L0x3, U575, PY32F030)
got no recipes. Their tests exist and were run on today's generator.

## The question, and the answer so far

Can one ADC module, configured by a recipe per chip, model the STM32 ADCs at least as well as today's
generator, with new chips needing only a recipe? On the four chips it was built on, it does much better than
today's generator. On the first held-out chip it needed new code. What it needs:

- **L151 enable.** ADON switches the ADC on, and software must wait for the read-only ready flag ADONS before
  starting a conversion. ADON may be cleared only when ADONS = 1 (RM0038 §12.3.1 p.269, ADC_SR bit 6 p.289).
  The module's enable versions are `adon` (no ready flag, F1/F4) and `aden_adrdy` (ADEN/ADDIS/ADRDY, G4/C0).
- PLAN.md's own design listed "ready: fixed wait | ADONS | ADRDY". The ADONS version was planned and not
  built: it is a gap in the build phase, not something unforeseeable.
- The recipe agent reported the gap as `none_fits`, and the checker reported it in plain words. Nothing was
  filled in.

## Counts

| | |
|---|---|
| sections | 11 |
| section versions | 16 (plus keys for flags, overrun, data) |
| module | `kicad_mcp/data/renode/TracewrightAdc.cs`, 699 lines, frozen at fa568a4 |
| layouts as recipes without new code | 4 build chips (by construction); 0 of 1 held-out chip tried |

Results on each chip's tests, written from the manuals by a separate agent. Words marked "not known" are not
judged.

| chip | role | recipe-built ADC | today's generator |
|---|---|---|---|
| STM32F103 | build | 35 / 35 | 16 / 35 |
| STM32F407 | build | 39 / 39 | 24 / 39 |
| STM32G431 | build | 48 / 48 | 22 / 48 |
| STM32C011 | build | 55 / 55 | 23 / 55 |
| STM32L151 | held out | not built (stop) | 0 / 50 (Renode's STM32_ADC stops the emulation at the first conversion: divide by zero) |
| STM32L0x3 | held out | not run (stop) | 33 / 55 |
| STM32U575 | held out | not run (stop) | 18 / 55 |
| PY32F030 | held out | not run (stop) | 44 / 52 |

The recipe-built ADC was changed after test failures on the build chips (the build phase). Each change and its
basis is in fa568a4 and 3191584; two of them follow a driver or are modelling choices, not manual statements.
The module was drafted while the test agent was writing the build chips' tests, and that agent was not allowed
to read it (0937055).

ST's unmodified G4 HAL (init, calibration, polled scan, DMA scan) on the G431, judged against values the test
agent wrote from the HAL sources and RM0440 (461ea37):
- recipe-built ADC: 19 passed, 1 not judged (the calibration factor);
- today's generator: 10 passed, 9 failed.

These HAL values are reported apart from the manual tests above.

Planted faults in the module, on the build chips (number of words that fail):

| fault | F103 | G431 |
|---|---|---|
| flag not cleared | 14 | 22 |
| calibration never ends | 5 | 31 |
| wrong channel order | 2 | 6 |
| conversion while off | 1 | 0 |

"Conversion while off" is not caught on G431: RM0440 calls that write forbidden, so the G4 tests don't try it.

L151, the one held-out recipe:

| | |
|---|---|
| recipe | 497 lines |
| look-ups | 23 |
| agent | about 97k tokens, 20 tool calls, 103 s |
| new module lines needed | not written (the freeze holds); one enable version with a ready flag |
| wrong picks caught by the check | none needed catching; 3 faults reported, none of them a slip |

The three check faults on the L151 recipe:
- enable fits no version (above);
- stop `adon_off` goes only with enable `adon` (a knock-on of the first);
- the SVD gives SQR1.L as 4 bits (20..23), while RM0038 p.270/p.301 says L[4:0], bits 24:20, up to 28
  conversions. The recipe follows the manual, and the check reports the disagreement with the SVD.

## Where a single module gets awkward

- **Silent defaults.** The module filled in defaults where a recipe left a behaviour out (resolution 12,
  overrun detection, EOC timing, how a flag clears). The check now requires those keys, so a checked recipe
  never reaches a default.
- **The check cannot judge a value.** In a planted test, a wrong value of an allowed key, or a right page cited
  for the wrong behaviour, passed the check: 9 of 12 wrong picks went through. Only the firmware tests catch
  those. So any recipe choice that no test exercises is not verified.
- **Flags.** The ready and calibration flags differ per family in small ways (ADONS, ADRDY with auto-off, CCRDY
  on a mode change, ADEN ignored after calibration). Each was one more version or key, and the L1 found one
  more.
- **Timing.** Conversion time (20 µs) and the ADC clock (4 MHz) are fixed, not taken from RCC. The 4-clock ADEN
  window passes its test only because any window catches an ADEN written right away.

## Faults found outside the ADC (generator, fixed in the harness only)

- G431: the DMAMUX outputs are not wired to the DMA.
- C011: the DMAMUX goes to `dma@0..`, but Renode's STM32G0DMA numbers its channels from 1.
- G431 (HAL run): the NVIC's SysTick frequency is unset, so the HAL's millisecond tick runs far too fast.
- L151: no RCC block at all.
- U575: no GPDMA block, so its DMA test fails on any ADC.

These belong in the wiring step as real generator fixes.

## Reproducing

- Manual tests: `python3 -I modelgen/adc/run_tests.py <chip> recipe|today <generated .repl> <work dir> 8`.
- The planted faults: the same command with `fault=<name>`.
- HAL run: `python3 -I modelgen/adc/hal/run_hal.py <HAL dir> <generated stm32g431.repl> <work dir> [today]`.
  The HAL commits used are stm32g4xx_hal_driver a600128, cmsis_device_g4 626ee41, cmsis_core 1f0cb46.
- The generated models: the family models (`familychips.json`) from this branch's generator, and PY32F030 from
  `modelgen/adc/heldout/py32chips.json` with `gen/newchip.py`.
- The results above were read from those runs' output. The outputs are not committed.

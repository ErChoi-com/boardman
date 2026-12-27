# STM32 families: what a generated model can be used for (2026-12-22, Renode 1.17.1)

> Written before a3fe4a1. Since then WBA52 is paired with its own SVD (STM32WBA52, ST's cmsis-svd-stm32), so
> the table's "paired with a U5 SVD" notes describe the run below, not today's pairing; see link_causes.md,
> "Wiring step 2". The table has not been rerun.
>
> Since then G071, G431, L151, L476, H562 and U575 have an ADC written from their manuals, and H5 and U5 a GPDMA of
> our own: see [newer_stm32.md](newer_stm32.md).

One part per STM32 family, 27 families (`gen/familychips.json`). Ten of them are families Renode ships a file
for (F0, F1, F4, F7, G0, H7, L0, L1, L5, WBA); here every family's model is generated from its SVD, the
shipped file is not used. Results are from one common run of all 27 (`gen/newchip.py`, then
`fw/family_run.py`).

## What "usable" means here

"Usable" means the generated model loads in Renode and our test firmware (`fw/irq.c`, written to ST's
reference manuals) passes every item that applies to the part. The items:

1. timer interrupt (TIM2 or TIM3 update);
2. USART1 receive interrupt;
3. a button on PA0 raises EXTI line 0;
4. a rising edge is filed in RPR1, not FPR1;
5. releasing it (a falling edge with no falling trigger) raises nothing;
6. masked line 2 (PA2) stays quiet and fires once unmasked;
7. EXTI line 1 takes port B only: PA1 is ignored, PB1 is taken.

**Which items apply.** `family_run.facts()` decides from the part's own SVD; nothing is written by hand.
- Item 4 applies only where the EXTI has separate rising and falling pending registers (RPR1/FPR1, the
  C0/G0/U5 layout). An EXTI with one pending register (PR, the F4 layout) has nothing to file the edge in,
  so the item is n/a there.
- The check is not run at all (counted as **not covered**) when the SVD lacks something it needs, or when it
  has a register map the firmware does not know. The reason is the code's own.

**The check is not independent of the SVD.** irq.c is written to the reference manuals, but its addresses,
interrupt numbers, register offsets and clock bits come from the same SVD the generator reads. An error
in the SVD can therefore pass in both. A block the harness cannot address in the model (a wrong or missing
block) is reported as a model fault, but a Renode script error is reported as "not checked". So a generator
fault that only shows as a script error would read as not checked.

**What the check does not cover.** It exercises GPIO, EXTI, one timer and one USART. ADC, SPI, I2C, DMA, USB
and clocks are not checked by any firmware run. The gaps column lists, from ST's data, the blocks of those
types that the model leaves out, or gives a class learned from another ST generation.

## The table

| family | part | result | items n/a | gaps (blocks not checked by the firmware) |
|---|---|---|---|---|
| C0 | C011 | usable | none | EXTI c0 gets BoardmanExtiG0, no example of this generation |
| C5 | C531 | usable with gaps | none | ADC v3_c5 gets STM32_ADC, no example of this generation; DMA lpdma v1 left out; EXTI h50 gets BoardmanExtiG0, no example of this generation; I2C v3 gets STM32F7_I2C, no example of this generation (only the WBA52 file, paired with a U5 SVD); SPI v5_i2s gets STM32WBA_SPI, no example of this generation; USB usb v4 left out; timer v2 gets STM32_Timer, no example of this generation (only the WBA52 file, paired with a U5 SVD) |
| F0 | F091 | usable | 4 | |
| F1 | F103 | **not run**: GPIOA has no MODER (F1's CRL/CRH map); irq.c sets pin modes in MODER | | ADC v1_f1, SPI v1, USB v1: no example of their generation |
| F2 | F205 | usable | 4 | |
| F3 | F303 | usable with gaps | 4 | ADC v3_f3 gets STM32H7_ADC, no example of this generation |
| F4 | F407 | usable | 4 | |
| F7 | F745 | usable | 4 | |
| G0 | G071 | usable | none | |
| G4 | G431 | usable with gaps | 4 | ADC v3_g4 gets STM32H7_ADC, no example of this generation; timer v2 gets STM32_Timer, no example of this generation (only the WBA52 file, paired with a U5 SVD) |
| H5 | H562 | usable with gaps | none | ADC v3_g4 gets STM32H7_ADC, no example of this generation; DMA gpdma v1 left out; EXTI h5 gets BoardmanExtiG0, no example of this generation; I2C v3 gets STM32F7_I2C, no example of this generation (only the WBA52 file, paired with a U5 SVD); SPI v5_i2s gets STM32WBA_SPI, no example of this generation; USB usb v4 left out; timer v2 gets STM32_Timer, no example of this generation (only the WBA52 file, paired with a U5 SVD) |
| H7 | H743 | **not run**: the firmware does not know H7's EXTI map (CPUIMR1 at 0x80, CPUPR1 at 0x88) | | |
| H7RS | H7R | **not run**: as H7 | | ADC v3_g4, SPI v5 from other generations' classes; GPDMA, USB OTG left out |
| L0 | L0x3 | usable with gaps | 4 | ADC v2_l0 gets STM32G0_ADC (Renode's files: STM32_ADC); USB usb v3 left out |
| L1 | L151 | usable with gaps | 4 | ADC v1_l1 gets STM32_ADC, no example of this generation; USB usb v1 left out |
| L4 | L476 | usable with gaps | 4 | ADC v3_l4 gets STM32H7_ADC (Renode's files: STM32L5_ADC) |
| L4+ | L4R5 | usable with gaps | 4 | ADC v3_l4 gets STM32H7_ADC (Renode's files: STM32L5_ADC); DMA dmamux v1 left out |
| L5 | L552 | usable with gaps | none | ADC v3_l4 left out; EXTI u5 gets BoardmanExtiG0 (Renode's files: STM32F4_EXTI); USB usb v3 left out |
| N6 | N657 | usable with gaps | none | ADC v3_n6 gets STM32_ADC, no example of this generation; DMA gpdma v1 left out; EXTI h5 gets BoardmanExtiG0, no example of this generation; I2C v3 gets STM32F7_I2C, no example of this generation (only the WBA52 file, paired with a U5 SVD); SPI v5_i2s gets STM32WBA_SPI, no example of this generation; USB otg v1 left out; timer v2 gets STM32_Timer, no example of this generation (only the WBA52 file, paired with a U5 SVD) |
| U0 | U073 | usable with gaps | none | EXTI u0 gets BoardmanExtiG0, no example of this generation; I2C v3 gets STM32F7_I2C, no example of this generation (only the WBA52 file, paired with a U5 SVD); USB usb v4 left out |
| U3 | U375 | **not run**: the SVD has no EXTI | | I2C v3 gets STM32F1_I2C (examples: STM32F7_I2C); GPDMA, USB v4 left out |
| U5 | U575 | usable with gaps | none | ADC v3_u5 gets STM32WBA_ADC/STM32_ADC, no example of this generation (only the WBA52 file, paired with a U5 SVD); DMA gpdma v1 left out; DMA lpdma v1 left out; EXTI u5 gets BoardmanExtiG0 (Renode's files: STM32F4_EXTI); I2C v3 gets STM32F1_I2C, no example of this generation (only the WBA52 file, paired with a U5 SVD); SPI v6 gets STM32H7_SPI, no example of this generation (only the WBA52 file, paired with a U5 SVD); USB otg v1 left out; timer v2 gets STM32_Timer, no example of this generation (only the WBA52 file, paired with a U5 SVD) |
| WB | WB55 | **not run**: the firmware does not know WB's EXTI map (C1IMR1, as WL). The model loads only with its ADC dropped: Renode's STM32H7_ADC throws at construction (ADC v3_l4 given the H7 class) | | ADC v3_l4 gets STM32H7_ADC (Renode's files: STM32L5_ADC); EXTI w gets STM32F4_EXTI, no example of this generation; USB usb v3 left out |
| WB0 | WB05 | **not run**: the SVD has no USART1 (its UART is named USART) and no EXTI | | ADC wb0: no example; DMAMUX left out |
| WBA | WBA52 | usable with gaps | none | ADC v2_wba gets STM32WBA_ADC, no example of this generation; DMA gpdma v1 left out; EXTI u3 gets BoardmanExtiG0, no example of this generation; I2C v3 gets STM32F1_I2C, no example of this generation (only the WBA52 file, paired with a U5 SVD); SPI v6 gets STM32H7_SPI, no example of this generation (only the WBA52 file, paired with a U5 SVD); timer v2 gets STM32_Timer, no example of this generation (only the WBA52 file, paired with a U5 SVD) |
| WL | WLE5 | **not run**: the firmware does not know WL's EXTI map (C1IMR1) | | EXTI left out |
| WL3 | WL33 | **not run**: as WB0 | | |

Item 4 is n/a on F4-layout EXTIs, as above. C0 and G0 count as usable without gaps: their only entry is our
own EXTI class, which is the block the firmware checks. "Our own class" is BoardmanExtiG0, written because Renode's
classes for that EXTI layout are wrong (`reports/gpio_exti.md`).

**Counts.**
- Usable, all applicable items passed: 19 families. Of these, 6 have no gap of the listed types (C0, F0, F2,
  F4, F7, G0) and 13 have gaps (C5, F3, G4, H5, L0, L1, L4, L4+, L5, N6, U0, U5, WBA).
- Does not load: none. WB loads only with its ADC dropped.
- Not run, so not covered: 8 (F1, H7, H7RS, U3, WB, WB0, WL, WL3).
- Of the 8, five are limits of our firmware (F1's GPIO map; H7, H7RS, WB and WL's EXTI maps), not of the
  generated models. Three are SVDs that lack the blocks the check needs (U3, WB0, WL3).

## Block generations across the 27 families

A generation is the register-block version embassy-rs/stm32-data-generated gives each peripheral
(`registers.version`, e.g. adc v2_g0). stm32-data groups ST's peripherals by register layout, from ST's SVDs
and CubeMX data. It is the closest per-peripheral version our data has; it is not ST's own IP version
string. "With an example" means one of Renode's own STM32 files has a block of that generation, so the
generator has something to learn its class from. It does not mean that class is right.

| block | generations | with an example | families with the block | generations with no example (families) |
|---|---|---|---|---|
| ADC | 18 | 7 (1 only from the WBA52 file) | 25 | adc v3_g4 (G4, H5, H7), adc v1_f1 (F1, F3), adc v1_l1 (L1), adc v2_wb1 (WB), adc v2_wba (WBA), adc v3_c5 (C5), adc v3_f3 (F3), adc v3_n6 (N6), adc v3_u3 (U3), adc wb0 (WB0), adc wb07 (WB0) |
| timer | 3 | 3 (1 only from the WBA52 file) | 25 |  |
| UART | 4 | 4 | 25 |  |
| I2C | 3 | 3 (1 only from the WBA52 file) | 25 |  |
| SPI | 9 | 5 (1 only from the WBA52 file) | 25 | spi v5_i2s (C5, H5, H7, N6), spi v2 (L0, L1), spi v1 (F1), spi v1_i2s (F1) |
| GPIO | 3 | 2 | 25 | gpio v2_l478 (L4) |
| EXTI | 12 | 4 | 24 | exti h5 (H5, N6), exti h50 (C5, H5), exti u3 (U3, WBA), exti w (WB, WL), exti c0 (C0), exti h7 (H7), exti u0 (U0), exti wle (WL) |
| DMA | 7 | 5 | 25 | gpdma v1 (H5, H7, N6, U3, U5, WBA), lpdma v1 (C5, U5, WBA) |
| USB | 5 | 2 | 23 | usb v4 (C0, C5, G0, H5, U0, U3, U5, WBA), usb v1 (F1, F3, L1), usb v2 (F3) |
| RCC | 54 | 8 (1 only from the WBA52 file) | 25 | rcc c0 (C0), rcc c0v2 (C0), rcc c5 (C5), rcc f0v1 (F0), rcc f0v2 (F0), rcc f0v3 (F0), rcc f0v4_f04 (F0), rcc f0v4_f07 (F0), rcc f1 (F1), rcc f100 (F1), rcc f1cl (F1), rcc f2 (F2), rcc f37 (F3), rcc f3v1 (F3), rcc f3v2 (F3), rcc f3v3 (F3), rcc f410 (F4), rcc f4_f407 (F4), rcc f4_f413 (F4), rcc f4_f446 (F4), rcc g0x0 (G0), rcc g4 (G4), rcc h5 (H5), rcc h50 (H5), rcc h54 (H5), rcc h5_ef (H5), rcc h7ab (H7), rcc h7rm0433 (H7), rcc h7rm0468 (H7), rcc h7rs (H7), rcc l0 (L0), rcc l1 (L1), rcc l4 (L4), rcc l4plus (L4+), rcc l4rm0394 (L4), rcc n6 (N6), rcc u0 (U0), rcc u3 (U3), rcc wb (WB), rcc wb0 (WB0), rcc wb07 (WB0), rcc wb1 (WB), rcc wba (WBA), rcc wba2 (WBA), rcc wl5 (WL), rcc wle (WL) |

Notes on the table:
- **Families.** ST's data files the H7RS parts under family H7, so "H7" in these columns includes H7RS.
  "With an example" credited only to Renode's WBA52 file is weak: that file is paired with a U5 SVD
  (`gen/pairs.tsv`), so its blocks are matched to U5 generations.
- **Classes.** A block of a generation with no example still gets a class: the one whose example's
  registers look most alike. That is a guess, and the generated repl says which example it came from.
- **Counts.** Counts of families are of families that have the generation in any ST part. Counts of
  generated models are lower: USB v4 is in 8 families, and our 27 parts leave it out in 4 models.

**Order of work by families helped.**
- RCC is the widest gap: 46 of its 54 generations have no example, in 25 families. Renode's STM32 RCC
  classes mostly hold register values, and no firmware check exercises clocks yet.
1. The ADC is left out, given another generation's class, or of a generation with no example in 16
   families. The class is picked by register-name likeness, not by
   generation:
   - v3_l4 gets STM32H7_ADC although Renode's own L552 file uses STM32L5_ADC, and that is why WB does not
     load;
   - L0's v2_l0 gets the G0 class.
   This is the ADC proof that comes next.
2. USB v4 is left out in 8 families.
3. GPDMA is left out in 6 families.

Reproduce: `python3 -I gen/generations.py <renode> gen/pairs.tsv gen/familychips.json <models dir> out.json`.

## Reproduce the table

```
python3 -I gen/newchip.py <renode> gen/pairs.tsv gen/familychips.json <dir>
cd fw; RENODE=<renode>/renode python3 -I family_run.py ../gen/familychips.json <dir> <out>
```

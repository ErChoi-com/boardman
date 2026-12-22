# STM32 families: what a generated model can be used for (2026-12-22, Renode 1.17.1)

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

**What the check does not cover.** It exercises GPIO, EXTI, one timer and one USART. ADC, SPI, I2C, DMA, USB
and clocks are not checked by any firmware run. The gaps column lists, from ST's data, the blocks of those
types that the model leaves out, or gives a class learned from another ST generation.

## The table

| family | part | result | items n/a | gaps (blocks not checked by the firmware) |
|---|---|---|---|---|
| C0 | C011 | usable | none | EXTI c0: our own class, no example of this generation |
| C5 | C531 | usable with gaps | none | ADC v3_c5 and SPI v5 from other generations' classes; LPDMA, USB v4 left out |
| F0 | F091 | usable | 4 | |
| F1 | F103 | **not run**: GPIOA has no MODER (F1's CRL/CRH map); irq.c sets pin modes in MODER | | ADC v1_f1, SPI v1, USB v1: no example of their generation |
| F2 | F205 | usable | 4 | |
| F3 | F303 | usable with gaps | 4 | ADC v3_f3 gets STM32H7_ADC (no example of v3_f3) |
| F4 | F407 | usable | 4 | |
| F7 | F745 | usable | 4 | |
| G0 | G071 | usable | none | |
| G4 | G431 | usable with gaps | 4 | ADC v3_g4 gets STM32H7_ADC (no example of v3_g4) |
| H5 | H562 | usable with gaps | none | ADC v3_g4, SPI v5 from other generations' classes; GPDMA, USB v4 left out |
| H7 | H743 | **not run**: the firmware does not know H7's EXTI map (CPUIMR1 at 0x80, CPUPR1 at 0x88) | | |
| H7RS | H7R | **not run**: as H7 | | ADC v3_g4, SPI v5 from other generations' classes; GPDMA, USB OTG left out |
| L0 | L0x3 | usable with gaps | 4 | ADC v2_l0 gets STM32G0_ADC, Renode's L071 file uses STM32_ADC; USB v3 left out |
| L1 | L151 | usable with gaps | 4 | ADC v1_l1: no example of its generation; USB v1 left out |
| L4 | L476 | usable with gaps | 4 | ADC v3_l4 gets STM32H7_ADC, Renode's L552 file uses STM32L5_ADC |
| L4+ | L4R5 | usable with gaps | 4 | ADC as L4; DMAMUX left out |
| L5 | L552 | usable with gaps | none | ADC v3_l4 and USB v3 left out |
| N6 | N657 | usable with gaps | none | ADC v3_n6, SPI v5 from other generations' classes; GPDMA, USB OTG left out |
| U0 | U073 | usable with gaps | none | USB v4 left out |
| U3 | U375 | **not run**: the SVD has no EXTI | | I2C v3 gets STM32F1_I2C (examples: STM32F7_I2C); GPDMA, USB v4 left out |
| U5 | U575 | usable with gaps | none | I2C v3 gets STM32F1_I2C; GPDMA, LPDMA, USB OTG left out |
| WB | WB55 | **does not load**: Renode's STM32H7_ADC throws at construction (ADC v3_l4 given the H7 class) | | |
| WB0 | WB05 | **not run**: the SVD has no USART1 (its UART is named USART) and no EXTI | | ADC wb0: no example; DMAMUX left out |
| WBA | WBA52 | usable with gaps | none | I2C v3 gets STM32F1_I2C; GPDMA left out |
| WL | WLE5 | **not run**: the firmware does not know WL's EXTI map (C1IMR1) | | EXTI left out |
| WL3 | WL33 | **not run**: as WB0 | | |

Item 4 is n/a on F4-layout EXTIs, as above. "Our own class" is TracewrightExtiG0, written because Renode's
classes for that EXTI layout are wrong (`reports/gpio_exti.md`).

**Counts.**
- Usable, all applicable items passed: 19 families. Of these, 6 have no gap of the listed types (C0, F0, F2,
  F4, F7, G0) and 13 have gaps (C5, F3, G4, H5, L0, L1, L4, L4+, L5, N6, U0, U5, WBA).
- Does not load: 1 (WB).
- Not run, so not covered: 7 (F1, H7, H7RS, U3, WB0, WL, WL3).
- Of the 7, four are limits of our firmware (F1's GPIO map; H7, H7RS and WL's EXTI maps), not of the
  generated models. Three are SVDs that lack the blocks the check needs (U3, WB0, WL3).

## Block generations across the 27 families

A generation is the register-block version embassy-rs/stm32-data-generated gives each peripheral
(`registers.version`, e.g. adc v2_g0). stm32-data groups ST's peripherals by register layout, from ST's SVDs
and CubeMX data. It is the closest per-peripheral version our data has; it is not ST's own IP version
string. "With an example" means one of Renode's own STM32 files has a block of that generation, so the
generator has something to learn its class from. It does not mean that class is right.

| block | generations in the 27 families | with an example | missing, by families affected |
|---|---|---|---|
| ADC | 18 | 7 | v3_g4 (G4, H5, H7), v1_f1 (F1, F3), v1_l1, v2_wb1 |
| timer | 3 | 3 | |
| UART | 4 | 4 | |
| I2C | 3 | 3 | |
| SPI | 9 | 5 | v5_i2s (4 families), v2 (2), v1, v1_i2s |
| GPIO | 3 | 2 | v2_l478 (1) |
| EXTI | 12 | 4 | h5, h50, u3, w (2 families each) |
| DMA | 7 | 5 | GPDMA v1 (6 families), LPDMA v1 (3) |
| USB | 5 | 2 | USB v4 (8 families), USB v1 (3), USB v2 (1) |

**Order of work by families helped.**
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

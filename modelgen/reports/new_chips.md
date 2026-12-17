# Nine chips the generator had never seen (2026-12-17)

Generated with `gen/newchip.py` (Linux, Renode 1.17.1 portable, the local pair set: `dl` cmsis-svd-data plus
the remapped `dl\svd` rows), then booted with `fw/test.c` through `fw/run.py`. The firmware sets PA5 (or the
chip's nearest pin) as an output and reads it back, starts a timer and reads its counter twice, runs one ADC
conversion with a timeout, and prints `HELLO <chip>` on a UART; Renode's unhandled-access warnings are counted.

| Chip | Register source | Loads | GPIO | Timer | ADC | UART | Gaps |
|---|---|---|---|---|---|---|---|
| STM32C011 (ST, M0+) | ST SVD (modm-io) | yes | yes | yes | converts | yes | SVD says CM0 with FPU (wrong; RM0490 says M0+) |
| STM32C011 | RM0490 text only (`gen/pdfsvd.py`) | yes | yes | yes | converts | yes | 307 of 348 SVD registers found at the right offset |
| STM32G431 (ST, M4) | ST SVD (modm-io) | yes | yes | yes | converts | yes | none seen |
| PY32F002A (Puya, M0+) | Puya SVD (py32f0-template) | yes | yes | yes | converts | yes | none seen |
| PY32F002A | Puya reference manual text only | yes | yes | yes | converts | yes | 129 of 140 SVD registers; the manual's address table has typo'd end addresses |
| CH32V003 (WCH, RV32EC) | ch32-rs SVD | yes | output yes, IDR reads 0 | yes | no model | yes | no PFIC: 17 interrupt lines left out; no ADC or RCC model |
| CH32V203 (WCH, RV32IMAC) | ch32-rs SVD | yes | output yes, IDR reads 0 | yes | no model | yes | no PFIC: 54 lines left out; no F1-style ADC in Renode |
| GD32VF103 (GigaDevice, RV32IMAC) | cmsis-svd-data | yes | output yes, IDR reads 0 | yes | no model | yes | SVD says CM3 (wrong); no ECLIC; AFIO dropped (wants 7 ports, chip has 5) |
| RP2040 (Raspberry Pi, M0+) | cmsis-svd-data | yes | no model | no model | no model | yes (PL011) | SIO, timer, ADC have no Renode class; I2C is DesignWare |
| LPC845 (NXP, M0+) | NXP mcux-soc-svd | yes | no model | yes (CTIMER) | no model | no | LPC_USART is the Flexcomm USART, not the LPC8xx one (TXDAT at 0x1C unhandled) |
| ESP32-C3 (Espressif, RV32IMC) | espressif/svd | yes | no model | no (TIMG counter is a stub) | no model | yes | no interrupt matrix; ESP32_TIMG implements only its watchdog |
| ATmega328P (Microchip, AVR) | not tried | no | | | | | Renode has no AVR core |

"Converts": end of conversion is flagged; DR reads 0 because no input voltage was fed. "IDR reads 0": Renode's
F1-style port does not reflect an output pin back into its input register, as the real part does.

## Generator changes these chips needed

- RISC-V cores from the datasheet's ISA string (`core` in `gen/newchips.json`), with no interrupt lines where Renode has
  no controller for the chip (counted, not wired to a missing nvic); RISC-V memory rounded up to whole 4 KB pages.
- Clones that rename an IP's registers (WCH's CTLR1 for ST's CR1) matched by register layout, with a same-kind
  check so a block of single bits (RP2040 PSM) is not taken for an EXTI.
- ARM PrimeCell IP (PL011, SP804, PL031) recognised by ARM's register names.
- Register names compared with and without the block's own prefix (ADC_CR and CR): leave-one-out on the local
  pair set goes from 569 found / 492 right class to 578 / 510; 19 of 19 hybrid models still load.
- No wire into a class whose shipped examples never take one (STM32WBA_EXTI has no GPIO inputs; Renode crashed).
- A placeholder xxx in a device name no longer vendor-matches XMC4XXX or MSP430F2XXX classes.
- TIM16/TIM17's own interrupt name no longer read as line 16; `prune_dangling` trims lists of blocks.
- `newchip.py` drops the block Renode blames even when it crashes with no file line (a cast or a missing variable).

## Timing numbers from the datasheets

Only the two reference manuals read as text give them: RM0490 (STM32C0) lists ADC sampling times of 1.5 to 160.5
ADC clock cycles plus 12.5 cycles per conversion, and the timer counter clock as fCK_PSC / (PSC + 1); the PY32F002A
manual lists 3.5 to 239.5 cycles. The SVDs name the SMP fields but not the cycle counts. The generated timers run
at the example's 10 MHz, not the chip's clock. Neither is used by the models yet.

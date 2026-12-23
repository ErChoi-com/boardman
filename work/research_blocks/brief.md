# Brief (2026-12-22)
QUESTION: Can a microcontroller simulator use ONE configurable module per peripheral type (ADC, timer, UART, I2C, SPI, GPIO/EXTI, DMA) and one configurable model per processor architecture, so that a new chip is mostly a new configuration? Where does that hold and where does it break?
SCOPE: STM32 first, then other makers. Good sources: makers' reference manuals and application notes, official register data, source code of Renode, QEMU, embassy stm32-data, modm, Zephyr, libopencm3. Forum posts and AI summaries are weak. Facts with sources, no opinions.

CLAIMS TO TEST (made to a user from memory; any may be wrong)
A. ST uses only a handful of ADC designs across all STM32 families; the differences are mostly settings, plus a few start-up sequences (power-up, calibration, ready flag).
B. The same holds for timers, UART, I2C, SPI, DMA and EXTI.
C. In Renode an ARM Cortex-M core is one model with a setting for the version; RISC-V likewise with extensions; Renode has no AVR core.
D. Other makers mostly need different peripheral modules; clones (GigaDevice, Puya, WCH) are close to STM32 with small differences; some makers license the same block (e.g. ARM PL011, Synopsys DesignWare).
E. Existing simulators use configurable modules in practice (or do they write separate classes per version?).
F. Bluetooth/WiFi inside a chip (ESP32, STM32WB, nRF52) can't be simulated properly, because radio hardware is hardly documented and the stacks are closed.

| slice | question |
|---|---|
| 1 | A: ADC designs across STM32 families |
| 2 | B: the other STM32 peripherals |
| 3 | C: processor cores in Renode, and how QEMU does it |
| 4 | D: other makers and licensed blocks |
| 5 | E: how simulators and driver projects structure variants |
| 6 | F: radio simulation that exists today |

SCHEMA of slices/N.md: ## CLAIMS (C<slice>.<n> | claim in own words | URL | confidence high/med/low), ## GAPS, ## CONFLICTS, ## HANDOFFS

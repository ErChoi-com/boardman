# SVD selection for Renode STM32H7 repls

Note: no new downloads were needed. Existing cmsis-svd-data (github.com/cmsis-svd/cmsis-svd-data, data/STMicro) copies in
C:\Users\ernes\renode-sim\dl\cmsis-svd-data were used. svd_extra\h7 was not created. Verification: run\gather\scripts\count_periph.py (XML parse only, nothing executed from SVDs).

## stm32h743.repl (includes stm32h7.repl)
- SVD: C:\Users\ernes\renode-sim\dl\cmsis-svd-data\data\STMicro\STM32H743x.svd
- Source: https://github.com/cmsis-svd/cmsis-svd-data/blob/main/data/STMicro/STM32H743x.svd
- Device name: STM32H743x (root <device>, 128 peripherals)
- Cover: 70/70 (peripheral base addresses below 0xE0000000, memory-mapped regions excluded)
- Notes: exact device match.

## stm32h747.repl (includes stm32h7.repl)
- SVD: C:\Users\ernes\renode-sim\dl\cmsis-svd-data\data\STMicro\STM32H7x7_CM7.svd
- Source: https://github.com/cmsis-svd/cmsis-svd-data/blob/main/data/STMicro/STM32H7x7_CM7.svd
- Device name: STM32H7x7_CM7 (123 peripherals)
- Cover: 69/70
- Notes: the only miss is flashController at 0x52002000 (H7x7_CM7 has no FLASH peripheral entry). Alternative STM32H7x5_CM7.svd covers 70/70 but is the H745/H755 device SVD, so it is not chosen as primary. STM32H7x7_CM4.svd covers 69/70 (same miss). Dual-core: CM7 used for the repl's cortex-m7 CPU.

## stm32h753.repl (includes stm32h743.repl)
- SVD: C:\Users\ernes\renode-sim\dl\cmsis-svd-data\data\STMicro\STM32H753x.svd
- Source: https://github.com/cmsis-svd/cmsis-svd-data/blob/main/data/STMicro/STM32H753x.svd
- Device name: STM32H753x (130 peripherals)
- Cover: 71/71
- Notes: exact device match.

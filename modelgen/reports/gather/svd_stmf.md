# SVD picks for Renode STM32 CPU repls

Coverage X/Y = distinct `@ sysbus` bases < 0xE0000000 from the repl plus its `using` parents, found as SVD `peripheral/baseAddress` values. Y includes memory-region bases (flash, SRAM, FSMC, bit-band, etc.) that no peripheral SVD lists, so the X/Y numbers understate peripheral coverage.

## Repl chains
- stm32f412.repl -> `using "./stm32f4.repl"` (stm32f4.repl has no further using). Union Y = 58.
- stm32f429.repl -> `using "./stm32f4.repl"`. Union Y = 57. Also sets `sysbus: init: ApplySVD @https://dl.antmicro.com/projects/renode/svd/STM32F429x.svd.gz`.
- stm32f042.repl -> `using "./stm32f0.repl"` (no further using). Union Y = 35.
- stm32f072.repl -> `using "./stm32f0.repl"`. Union Y = 35.
- stm32l072.repl -> `using "./stm32l071.repl"` (no further using). Union Y = 36.

## Per repl

### stm32f412
- Pick: `C:\Users\ernes\renode-sim\dl\cmsis-svd-data\data\STMicro\STM32F412.svd`
- Source: https://github.com/cmsis-svd/cmsis-svd-data/blob/main/data/STMicro/STM32F412.svd (local clone HEAD c65f8551)
- Device: STM32F412, 70 peripherals, cover 46/58.
- Alt: `C:\Users\ernes\renode-sim\dl\svd_extra\stmf\modm_STM32F412.svd`, source https://github.com/modm-io/cmsis-svd-stm32/blob/main/stm32f4/STM32F412.svd. 62 peripherals, cover 45/58. Not preferred.

### stm32f429
- Pick: `C:\Users\ernes\renode-sim\dl\cmsis-svd-data\data\STMicro\STM32F429.svd`
- Source: https://github.com/cmsis-svd/cmsis-svd-data/blob/main/data/STMicro/STM32F429.svd
- Device: STM32F429, 92 peripherals, cover 49/57.
- Notes: The repl itself loads the Antmicro file (`ApplySVD` above). Local copy `C:\Users\ernes\renode-sim\dl\svd\STM32F429x.svd` (83 peripherals, cover 49/57) is byte-identical to the decompressed `dl\svd\STM32F429x.svd.gz`. Same coverage, fewer peripherals. Renode uses the Antmicro file at runtime, so keep it if you want behavior to match the repl. Modm alt `dl\svd_extra\stmf\modm_STM32F429.svd` (84 peripherals, 49/57) is also equivalent in coverage.

### stm32f042
- Pick: `C:\Users\ernes\renode-sim\dl\svd_extra\stmf\modm_STM32F0x2.svd`
- Source: https://github.com/modm-io/cmsis-svd-stm32/blob/main/stm32f0/STM32F0x2.svd
- Device: STM32F0x2 (generic F042/F072 family name), 44 peripherals, cover 30/35.
- Alt: `C:\Users\ernes\renode-sim\dl\cmsis-svd-data\data\STMicro\STM32F042x.svd`, 34 peripherals, cover 22/35. Clearly weaker, so not preferred.

### stm32f072
- Pick: `C:\Users\ernes\renode-sim\dl\cmsis-svd-data\data\STMicro\STM32F072x.svd`
- Source: https://github.com/cmsis-svd/cmsis-svd-data/blob/main/data/STMicro/STM32F072x.svd
- Device: STM32F072x, 43 peripherals, cover 30/35.
- Notes: Ties with modm F0x2 on coverage (30/35). The cmsis file is device-specific, so it is chosen over the generic F0x2.

### stm32l072
- Pick: `C:\Users\ernes\renode-sim\dl\cmsis-svd-data\data\STMicro\STM32L0x2.svd`
- Source: https://github.com/cmsis-svd/cmsis-svd-data/blob/main/data/STMicro/STM32L0x2.svd
- Device: STM32L0x2, 47 peripherals, cover 33/36.
- Alt: `C:\Users\ernes\renode-sim\dl\svd_extra\stmf\modm_STM32L0x2.svd`, source https://github.com/modm-io/cmsis-svd-stm32/blob/main/stm32l0/STM32L0x2.svd. Same peripheral count and coverage, different bytes (cmsis 728474 B, modm 829235 B). Either works.

## Downloads
New dir: `C:\Users\ernes\renode-sim\dl\svd_extra\stmf\` (created by this task). Files, all raw from github.com/modm-io/cmsis-svd-stm32/main:
- modm_STM32F412.svd (1847081 B)
- modm_STM32F429.svd (2118381 B)
- modm_STM32F0x2.svd (1098557 B)
- modm_STM32L0x2.svd (829235 B)

## Unresolved
- No Keil pack or ST pack was fetched. The cmsis-svd-data and modm sources were enough to pick one file per repl.
- Missing bases that no candidate SVD covers include 0x40004C00 and 0x40005000 on F4 (UART4/5 region, which may simply not exist on these parts) and several F0 entries. These are inherited from the shared parent repls, not from the SVD choice.

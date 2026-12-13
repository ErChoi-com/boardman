# SVD selection for Renode CPU repls

Source for all four: local clone of https://github.com/cmsis-svd/cmsis-svd-data (commit c65f8551, 2025-01-05), already in `C:\Users\ernes\renode-sim\dl\cmsis-svd-data\data\Atmel\`. No new downloads were needed, so `C:\Users\ernes\renode-sim\dl\svd_extra\sam\` was created empty and left unused.

Cover = repl `@ sysbus 0x...` bases below 0xE0000000 that match an SVD peripheral baseAddress (X/Y). Misses are mostly memory regions (flash/sram/boot/rom), which SVD does not describe, and Python peripherals.

## atsamd21j17d-aft.repl (no `using`)
- SVD: `C:\Users\ernes\renode-sim\dl\cmsis-svd-data\data\Atmel\ATSAMD21J17D.svd`
- URL: https://github.com/cmsis-svd/cmsis-svd-data/blob/main/data/Atmel/ATSAMD21J17D.svd
- Device: ATSAMD21J17D (root `<device>`, 37 peripherals)
- Cover: 8/11. Misses: flash0 0x0 and sram0 0x20000000 (memory, not in SVD); gpio_b 0x41004480 (SVD models PORT as one peripheral at 0x41004400 covering both groups, so this is a register-group offset, not a mismatch).
- Notes: best match. Repl's own SAMD21 peripheral set aligns with this SVD.

## atsamd51g19a.repl (no `using`)
- SVD: `C:\Users\ernes\renode-sim\dl\cmsis-svd-data\data\Atmel\ATSAMD51G19A.svd`
- URL: https://github.com/cmsis-svd/cmsis-svd-data/blob/main/data/Atmel/ATSAMD51G19A.svd
- Device: ATSAMD51G19A (root `<device>`, 56 peripherals)
- Cover: 1/6. Misses: flash0 0x0 and sram0 0x20000000 (memory); pac_intflag 0x40001010, pac_status 0x40001040, gclk_phctrl1 0x40001C84 (Python peripherals placed inside PAC/GCLK register ranges, so they will not match a peripheral base by design).
- Notes: the only real peripheral in the repl with a baseAddress match is sercom3 at 0x41014000 (via the SVD's SERCOM3 entry; counted in the hit). Low cover is structural to this repl, not an SVD problem. Use this SVD as the best available.

## sam4s16c.repl -> `using platforms/cpus/sam4s.repl`
- SVD: `C:\Users\ernes\renode-sim\dl\cmsis-svd-data\data\Atmel\ATSAM4S16C.svd`
- URL: https://github.com/cmsis-svd/cmsis-svd-data/blob/main/data/Atmel/ATSAM4S16C.svd
- Device: ATSAM4S16C (root `<device>`, 31 peripherals)
- Cover: 18/27 (bases from parent sam4s.repl included; sam4s16c.repl itself only overrides flash size 0x100000 and sram size 0x20000).
- Parent addresses used: boot 0x0, flash 0x400000, rom 0x800000, sram 0x20000000, sram_bb bitband, tc0_1_2 0x40010000, tc3_4_5 0x40014000, usart0 0x40024000, usart1 0x40028000, adc 0x40038000, dacc 0x4003C000, PMC_SR 0x400E0468, uart0 0x400E0600, uart1 0x400E0800, eefc 0x400E0A00, rstc 0x400E1400, wdt 0x400E1450, peripheral_bb, sram0-3 0x60000000/61/62/63000000, crc 0x40044000, pioA 0x400E0E00, pioB 0x400E1000, pioC 0x400E1200, spi 0x40008000, twi0 0x40018000, twi1 0x4001C000, dwt 0xE0001000 (not counted, above limit), nvic.
- Misses (9): boot, flash, rom, sram (memory), sram0-3 (memory), PMC_SR (Python peripheral).
- Notes: matching SAM4S family SVD; the parent's peripheral set is the shared basis for both sam4s repls.

## sam4s8b.repl -> `using platforms/cpus/sam4s.repl`
- SVD: `C:\Users\ernes\renode-sim\dl\cmsis-svd-data\data\Atmel\ATSAM4S8B.svd`
- URL: https://github.com/cmsis-svd/cmsis-svd-data/blob/main/data/Atmel/ATSAM4S8B.svd
- Device: ATSAM4S8B (root `<device>`, 28 peripherals)
- Cover: 16/27 (parent sam4s.repl bases; sam4s8b.repl overrides flash size 0x80000 and sram size 0x20000 only).
- Misses (11): boot, flash, rom, sram, sram0-3 (memory); tc3_4_5 0x40014000 and pioC 0x400E1200 (not present in this SVD's peripheral list for the 8B variant); PMC_SR 0x400E0468 (Python peripheral).
- Notes: the 8B part has fewer peripherals than the 16C (28 vs 31), which accounts for the lower cover. Use the 8B-specific SVD, not the 16C one.

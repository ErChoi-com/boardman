# Merge of partial generator patches into gen/ (2026-12-13)
Backup: gen_premerge/. Raw: run/merge/eval_*.txt, loadcheck.txt, compare.txt; run/load2/; run/cmp2/.

## Merged
- ra: hex IRQ indices; nearest() same-name tie-break; write_repl keeps nvic prop; pair.py chip-name-closest covering SVD (imxrt1064->MIMXRT1064, r7fa2e1a9->R7FA2E1A9, r7fa4m1a->R7FA4M1AB, sam_e70->ATSAME70Q19B).
- sam: _svd_twin, PIO letters, desc + _acronym fallback, MIN_CLASS_SIMILARITY.
- nrf: derivedFrom window/arrays, _count numberOf*, _alternates, _windows, _block_word/_abbreviates, kind-only ambiguity; compare counts windowed bases.
- full: generate(reserved=), repl_text(); used by compare.hybrid and evaluate.
- stml: compare.references() suite discovery. loadcheck: --console, quoted PLATFORM_LOADED echo.
- from_library reconciled: returns (class, word); key ((vendor whole, run), named, kind, like, word, -len); kind-only rejected on same-vendor tie; acronym fallback.
- Added: outside_svd() span-based reserved names; MULTILINE ''' handling in read_repl/drop_blocks.

## Rejected
gen_full boot/image/standalone (out of scope); nrf/sam loadcheck variants; nrf self-link; nrf _library_name (folded into _name).

## Evaluate shipped/found/type/name/irq
premerge 608/461/410/416/355 -> merged 617/506/453/462/389 (beats each patch alone).
Losses only wrong-class finds on Memory/Python blocks (f746 flash_regs/dma2d, h7 pwr, l071 syscfg, wba52 exti).

## Loadcheck: 6/20 load (max32652, nrf52840, r7fa2e1a9, sam_e70, stm32f0, l151)
- f103/f746/f777/l552 crc, g0 rng: E38 unsupported STM32 series enum (_enum_for picks a series the class rejects)
- f4: rcc rtcPeripheral ref 'rtc' not STM32F4_RTC
- l071: usb_fs usbSRAM 'usb_sram' not ArrayMemory
- h7: adc3 dmaChannel 115 > 94
- imxrt1064: E21 dmamux0 IMXRT700_DmaMux registration
- k6xf: phy @ eth (generated ENET named differently)
- r7fa4m1a: portMisc undefined; r7fa6m5b: icu undefined; wba52: exti dropped (ctor args unknown) but GPIO links point to it
- s32k118: PORTA got PIT class (overlap); sam4s: rtc got SAM4S_RSTC (overlap)

## Compare (pass/reference)
stm32f0 5/6 (adc: STM32_ADC instead of STM32F0_ADC); nrf52840 4/17 (no Zephyr UART banner: runtime clock/RTC/UARTE); sam_e70 0/6 (GEM setup); max32652 0/1 (gpio dropped: MAX32650_GPIO numberOfPins has no register array); r7fa2e1a9 0/1 (no UART output); l151 no reference test.

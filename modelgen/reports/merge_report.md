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

## Known gaps (2026-12-14, user's pair set, Linux, Renode 1.17.0)
None of these is fixed. Each needs data the SVD does not hold, or a general rule not yet written.
- **Single output taken as the interrupt.** f4's RCC SVD interrupt (5) is wired to Timer9Reset,
  STM32F4_RCC's only GPIO output, giving `Timer9Reset -> nvic@5`. Renode ships
  `Timer9Reset -> timer9@255`: the output is a reset line to TIM9, not an interrupt. `svdrepl._conn`
  falls back to "the only output" when no output is named like the interrupt's role.
- **Shared-interrupt combiners lost.** l071's DMA1 is wired `[0-6] -> nvic@[11, 11, 11, 11, 11, 11, 11]`.
  Renode ships `0 -> nvic@9`, `[1, 2] -> nvicInput10@[0, 1]` and `[3-6] -> nvicInput11@[0-3]`: channels
  2-3 and 4-7 share an NVIC line through CombinedInput blocks. The SVD names one interrupt per
  channel group (DMA1_Channel1, DMA1_Channel2_3, DMA1_Channel4_7), but `_line_groups` reads such
  names only when they start with the block's own name (EXTI0_1). The example's range is then carried
  over by order and lands on one line.
- **Registers past the first addressBlock.** A block's register window (`_windows`, `registers`)
  comes from its first addressBlock. Registers an SVD puts in a second addressBlock are outside the
  window, so they can be narrowed away.
- **Board and chip constants.** Clock frequencies (`frequency`, `systickFrequency`) and Renesas ICU
  event numbers are copied from the closest example; the SVD has neither. Measured: wba52 timers
  10 MHz vs Renode's 16 MHz; r7fa6m5b SCI 32 MHz vs 50 MHz, and SCI0 wired `icu@113` where Renode has
  `icu@0x180`. These alone can fail every UART test of a chip.
- **Another family's class from the nearest example.** `nearest()` matches by registers across a
  vendor's families: the RA2E1's ports become RenesasRA6_GPIO and the RA6M5's become RenesasRA2_GPIO.
  The RA2E1 board then fails to load (E43: RenesasRA6_GPIO has 6 IRQs, the board wires 13).
- **Blocks a board names but the generator leaves out.** max32652-evkit names gpio2. The hybrid
  drops it (a left-out SVD block), so the board does not load (E01). This is counted in left_out.
- **Questionable pair.** The user's pairs.tsv pairs stm32wba52 with STM32U5Gx.svd. Interrupt numbers
  differ from the WBA's (i2c1 43 vs 55), so wba52 results measure a U5 SVD against a WBA model.
- **Shims the firmware polls.** Renode ships some blocks as Python shims that answer ready bits (h7
  `pwr`). The generated class has other registers, so the firmware polls forever. On h7 this makes 29
  reference tests time out. See `local_fixes.md`.
- **One Renode block, several SVD blocks, or several regions.**
  - h7's `ethernet` registers three regions. The generator leaves Ethernet_MAC out, so the board that
    names `ethernet` fails to load (30 tests).
  - f4's SVD splits the MAC into MAC, MMC, PTP and DMA blocks. The generated SynopsysEthernetMAC takes
    only MAC's 0x100 window, and Ethernet_DMA reads find nothing.
- **Properties of a class with no other example.** A class with no other example (NRF52840_UART,
  STM32L0_RCC, STM32H7_RCC) gets no properties under leave-one-out. nrf52840 loses
  `easyDMA: true` (24 tests). l071 and h7 lose their RCC's `systick`/`rtc`/`lptimer`.
  - The catalogue does not settle these names either. `classes.json` lists STM32H7_RCC's optional
    parameters as `nvic`, `dwt` and so on, but Renode 1.17.0's own h7 file sets `systick: nvic`.
    Filling optional arguments from the catalogue is unsafe until the catalogue is rebuilt on the
    Renode that loads the models.
- **Links below the class majority.** GPIO -> EXTI is direct on F0/F4/G0/L0/WBA but goes through
  syscfg on H7/F7/L5. That is fewer than half of STM32_GPIOPort's examples, so l071's ports get no
  EXTI link. l071's EXTI also gets no `numberOfOutputLines` and no NVIC wiring.

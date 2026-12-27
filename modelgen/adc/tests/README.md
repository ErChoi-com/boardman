# ADC expected results, written from ST's reference manuals

Firmware and expected results for ADC1 of four chips, written from the reference manuals only, before any
model exists (PLAN.md, "Expected results first"). Nothing here was run against a model or a chip; the
firmware was only compiled.

| chip | firmware | expected results | sources | manual |
|---|---|---|---|---|
| STM32F103 | `f103.c` | `f103.expected.json` (40 words, 5 "not known") | `f103.sources.md` | RM0008 Rev 21 |
| STM32F407 | `f407.c` | `f407.expected.json` (42 words, 3 "not known") | `f407.sources.md` | RM0090 Rev 23 |
| STM32G431 | `g431.c` | `g431.expected.json` (51 words, 3 "not known") | `g431.sources.md` | RM0440 Rev 9 |
| STM32C011 | `c011.c` | `c011.expected.json` (58 words, 3 "not known") | `c011.sources.md` | RM0490 Rev 6 |

Each register write in a `.c` file carries its source as `/* S: <section> <page> */`; `<chip>.sources.md`
lists every expectation and every such write, with the manual section and page.

## Build

```
arm-none-eabi-gcc -mcpu=cortex-m3 -mthumb -Os -ffreestanding -nostdlib -nostartfiles \
    -DRAM_BASE=0x20000000u -T link.ld -o f103.elf f103.c -lgcc
```
F407 and G431: `-mcpu=cortex-m4`; C011: `-mcpu=cortex-m0plus`. `link.ld`: flash 0x08000000 (16 KiB), SRAM
0x20000000 (8 KiB); the vector table (stack pointer, reset) is at 0x08000000, the stack at the top of SRAM.
All four build without warnings (`-Wall -Wextra`), 1.2 to 2.3 KiB each.

## What a harness does

1. Load the ELF (flash at 0x08000000) and apply the inputs in `<chip>.expected.json` → `inputs` before reset:
   channel number → volts, with VREF+ = `vref_volts` (3.3 V). All four chips use channel 1 = 0.5 V,
   channel 3 = 1.5 V, channel 5 = 2.5 V. The voltages stay constant for the whole run.
2. Run from reset. The firmware uses no interrupts. It ends in an endless loop after writing word 0.
   Budget: every wait polls at most 3,000,000 times (`TIMEOUT`) and every "this must not happen" check
   polls 300,000 times (`ABSENT`), so a run that never ends its loop is a harness or model fault.
   On a chip the whole run takes well under a second.
3. Read `len(results)` 32-bit words from `RAM_BASE + 0x100` and compare word `i` with `results[i].expect`:
   - a number: must be equal;
   - `{"min": a, "max": b}`: a <= value <= b (conversion results: round(V / 3.3 × (2^bits − 1)) ± 2 LSB,
     shifted where the data are left aligned);
   - `"not known"`: record the value, do not judge it (the manual does not settle it; see `source`).
4. Word 0 must be `0xADC0D0D0` (2915094736), else the run did not reach its end and the rest is partial.

`resolution_bits` is 12 (the default); words named `RES8`/`RES6` use 8 or 6 bits, as their ranges show.
The DMA tests write three words at `RAM_BASE + 0x800` (pre-filled with 0xA5A5A5A5); the firmware copies
them, masked to bits 15:0, into the result words, so a harness need not read them.

## Word layout

Words 0-3 are the same on every chip:

| word | name | expected |
|---|---|---|
| 0 | `DONE` | 0xADC0D0D0 |
| 1 | `ERR_FIRST` | 0: first timeout code |
| 2 | `ERR_COUNT` | 0: number of timeouts |
| 3 | `ERR_LAST` | 0: last timeout code |

The other words are named `<test>_<what>`, test letters as in the task: `A` power-up / regulator,
`B` calibration, `C` enable and ready, `D` one software-started conversion of channel 5, `E` channels
5, 1, 3 by polling EOC (and the way EOC clears), `F` the same by DMA, `G` overrun, `H` stop, `I`
chip-specific dependencies. The full list with indexes is `results` in each `.expected.json` (the
`#define W_...` block at the top of each `.c` is the same list). A name ending in `_CHn` holds a result
of channel n; flags are recorded as 0/1.

Chip-specific (`I`) tests:
- F103: writing ADON = 1 while it is 1 starts a conversion; not when another CR2 bit changes in the same
  write; left alignment (bits 15:4).
- F407: RES in CR1 (8-bit); 6-bit left alignment is byte based (bits 7:2). `G` also checks that a trigger
  is ignored while OVR = 1, and recovery after clearing OVR. `H` checks that SWSTART cannot be set with
  ADON = 0.
- G431: OVRMOD = 1 (DR holds the newest data; `G` checks OVRMOD = 0); RES in CFGR bits 4:3 and 6-bit
  left alignment; CALFACT written while ADEN = 1 reads back; ADEN ignored during 4 ADC clock cycles after
  ADCAL clears (ADC clock slowed to SYSCLK/256 so the window is about 1000 CPU cycles); DEEPPWD = 1
  clears ADVREGEN. `D` checks that reading DR clears EOC but not EOS.
- C011: CALFACT relation after calibration (DR[6:0] = CALFACT) and write-back of factor + 1 while ADEN = 1
  (`B` words); CHSELRMOD = 0 with SCANDIR = 1 / 0 (order 5,3,1 / 1,3,5) against CHSELRMOD = 1 (any
  order, used in `E`, `F`); RES in CFGR1, writable only with ADEN = 0; 6-bit left alignment; OVRMOD = 1;
  ADEN ignored right after calibration (as on G431). CFGR1 is written only with the ADC disabled, so the
  firmware disables and re-enables the ADC around each change (the opposite of G431, where the
  configuration is written with ADEN = 1).

"Conversion while off" is tested on F103 and F407 only (`H_EOC_SWSTART_WHILE_OFF`), where the manual says
what happens. On G431 and C011, setting ADSTART with ADEN = 0 is a forbidden write with undefined result
(RM0440 §21.4.10 p.609, RM0490 §16.4.7 p.299), so it is not tested.

## Error codes

A wait that times out records its code in words 1-3 and the firmware goes on. Codes are `0xE<t><nn>`:
`<t>` is the test (2 = b … 9 = i; the configuration between tests counts with the next test) and `<nn>`
numbers the waits in that test. Each code is used by one wait only. `<chip>.sources.md` → "Timeout codes"
lists each code with its line; where a helper gets a code it uses more than one:
`stop_disable(n)` uses n (ADSTP/ADSTART clear) and n + 1 (ADEN clear); `read3(n)` (C011) uses n..n+2
for the three EOCs and n + 3 for ADSTART clear; codes in a loop are `base + i`.
`enable(n)` waits for ADRDY, `cfgr1(.., n)` and `chselr(.., n)` (C011) wait for CCRDY.

Checks that something must *not* happen (`appears()`, e.g. EOC after SWSTART with ADON = 0) are results,
not errors: they record 1 if the flag appears within 300,000 polls, else 0.

## Clocks, pins and DMA used

| chip | ADC clock | pins (analog) | DMA |
|---|---|---|---|
| F103 | HSI 8 MHz, PCLK2/2 = 4 MHz (ADCPRE) | PA1, PA3, PA5 (CRL MODE/CNF = 00) | DMA1 channel 1 |
| F407 | HSI 16 MHz, PCLK2/2 = 8 MHz (ADC_CCR.ADCPRE) | PA1, PA3, PA5 (MODER = 11) | DMA2 stream 0 channel 0 |
| G431 | SYSCLK (HSI16) via RCC_CCIPR.ADC12SEL = 10, CKMODE = 00, PRESC /1; /256 in I | PA0, PA2, PB14 | DMAMUX ch 0 (request 5) → DMA1 ch 1 |
| C011 | PCLK/2 (CKMODE = 01); SYSCLK/256 (asynchronous) in I | PA1, PA3, PA5 | DMAMUX ch 0 (request 5) → DMA1 ch 1 |

DMA transfers are 32-bit to 32-bit from ADC_DR (RM0008 §11.12 p.237 asks for word access), 3 items, one shot.

## What the manuals left unclear

1. **Pins and timing values are in the datasheets, not the reference manuals:** channel-to-pin mapping
   (RM0008 Table 65 p.218, RM0440 §21.4.4 p.598 refer to the datasheet), tSTAB (F1, F4),
   tADCVREG_STUP (G4, C0), maximum ADC clock (F4, G4, C0). The firmware uses long fixed delays.
2. **F103, SWSTART needs EXTTRIG?** SWSTART starts a group "if SWSTART is selected as trigger event by
   EXTSEL" (§11.12.3 p.241); whether EXTTRIG must also be 1 is not said. The firmware sets EXTTRIG = 1
   and EXTSEL = 111 (Table 67 lists SWSTART among the external triggers, p.225).
3. **F103, polling a sequence:** "When using scan mode, DMA bit must be set" (§11.3.8 p.221) and EOC is
   set "at the end of a group channel conversion" (p.237), so per-channel EOC polling of a scan is not
   described. Test E therefore uses three single conversions in the order 5, 1, 3; test F uses scan + DMA.
4. **F103 has no overrun flag.** That DR then holds the newer result is inferred from §11.3.4 p.219
   (data stored in DR at each end of conversion) and §11.8 p.227. What reserved SR bit 5 reads is not
   stated ("not known"). Same for reserved CR2 bits on F407 (`B_NO_CALIBRATION`, "not known").
5. **F103 calibration:** the value left in DR ("calibration codes are stored in ADC_DR", p.223) and whether
   calibration sets EOC are not given; whether calibration survives ADON = 0 is not given (the firmware
   recalibrates after power-up, as recommended on p.223).
6. **Does a DMA read of DR clear EOC?** Not stated for F103 (`F_EOC_AFTER_DMA` "not known"); not recorded
   on the others.
7. **F407, DR after an overrun** (which of the two results it holds) is not stated (`G_DR` "not known").
8. **F407, triggers while OVR = 1 without DMA:** §13.8.1 p.402 says that after an overrun (DMA mode) further
   regular triggers are ignored; §13.8.2 p.402 says the EOCS = 1 case is managed "the same", with recovery
   "clear OVR, then trigger". `G_EOC_SWSTART_WHILE_OVR = 0` is that reading. Whether the ignored SWSTART
   stays pending and fires when OVR is cleared is not stated (`G_CONVERTED_WITHOUT_NEW_START` "not known";
   the firmware copes with both).
9. **F407, SWSTART readback with ADON = 0:** "can be set only when ADON = 1" (p.420) is read as "reads 0".
10. **G431, CALFACT write:** §21.4.8 p.605 says a written factor is injected at the next conversion start;
    §21.7.22 p.704 says it is "applied once a new single-ended calibration is launched". Only the readback
    is tested.
11. **G431, DEEPPWD = 1 written together with ADVREGEN = 1:** the note on p.603 says ADVREGEN is cleared
    automatically; the firmware writes both bits as 1 and expects ADVREGEN to read 0.
12. **G431, ADC12SEL:** described as the clock "used by the ADC interface" (p.323) while §21.4.3 p.596 uses
    it as the kernel clock (CKMODE = 00). The firmware sets ADC12SEL = SYSCLK and CKMODE = 00; the
    synchronous CKMODE ≠ 00 path is not tested.
13. **ADRDY after ADDIS** (G431, C011): not stated; C011's "clear ADRDY (optional)" after disabling
    (p.295) hints it may stay 1 ("not known").
14. **Overrun with OVRMOD = 0 when the last conversion of a sequence is discarded** (G431, C011): whether EOS
    is set and ADSTART cleared is not stated. The firmware waits on OVR, then stops with ADSTP if needed;
    EOS is not judged. Likewise EOS/ADSTART after a one-shot DMA end are not recorded.
15. **C011, CCRDY with the ADC disabled:** the firmware configures channels (CHSELRMOD, SCANDIR, CHSELR)
    with ADEN = 0 and waits for CCRDY (`C_CCRDY_*` = 1). The manual does not say whether CCRDY works while
    disabled, nor what happens to the very first CHSELRMOD change after reset (CCRDY = 0 at reset, and
    "if CCRDY is not yet asserted after channel configuration, the value written to this bit is ignored",
    p.332).
16. **C011, resolution format:** §16.5.2 p.305 says "the result of the conversion is always 12 bits wide and
    any unused LSB bits are read as zeros", while Figure 43 p.309 shows 8-bit right-aligned data in bits
    7:0 and 6-bit left-aligned data in bits 7:2. The expectations follow Figure 43 (it is the stated ADC_DR
    format, §16.6.1).
17. **C011, DMAMUX channel → DMA channel:** RM0490 §12.3.2 p.244 says only that the mapping is
    "hardwired". DMAMUX channel 0 → DMA1 channel 1 is assumed as RM0440 §13.3.2 p.419-420 states it for
    the G4.
18. **ADEN right after calibration** (G431, C011): the window is "four ADC clock cycles after ADCAL is
    cleared by hardware". The firmware slows the ADC clock to /256 so its ADEN write (a few CPU cycles after
    it reads ADCAL = 0) lands inside the window; a model must count this window in ADC clock cycles.
19. **Timing assumed by polling tests:** test E reads each result before the next conversion completes,
    which holds on a chip (sample times of 160 to 640 ADC cycles). A model that finishes a whole sequence
    at once will show an overrun and lost data there.

## Second set: STM32L151, STM32L053 (L0x3), STM32U575, PY32F030

Written the same way, from the reference manuals only, and only compiled.

| chip | firmware | expected results | sources | manual |
|---|---|---|---|---|
| STM32L151 | `l151.c` | `l151.expected.json` (50 words, 0 "not known") | `l151.sources.md` | RM0038 Rev 18 |
| STM32L053 (L0x3) | `l0x3.c` | `l0x3.expected.json` (58 words, 3 "not known") | `l0x3.sources.md` | RM0367 Rev 8 |
| STM32U575 (ADC1) | `u575.c` | `u575.expected.json` (59 words, 4 "not known") | `u575.sources.md` | RM0456 Rev 7 |
| PY32F030 | `py32f030.c` | `py32f030.expected.json` (52 words, 0 "not known") | `py32f030.sources.md` | PY32F030 reference manual V1.2 (Chinese) |

Build as above with `-mcpu=cortex-m3` (L151), `-mcpu=cortex-m0plus` (L0x3, PY32F030) or `-mcpu=cortex-m33`
(U575); all four build without warnings with `-Wall -Wextra` (1.6 to 2.2 KiB). `link.ld` is unchanged.
PY32F030 citations read `PY32F030_RM §x.y p.N`: the Chinese manual's own section numbers and its "N/412" page
footer (the English PY32F003 manual was only a reading aid; the SVD was used only to cross-check base addresses).
U575 results are 14-bit (`resolution_bits` = 14 in its JSON; named `RES12`/`RES8` words use 12 or 8 bits).
Timeout codes `0xE1nn` belong to test `a` (L151 HSIRDY/ADONS, U575 LDORDY); the rest are as above. On U575
`stop(n)` uses only n; on L151 `on(n)`/`off(n)` wait for ADONS and `seq(.., n)` for RCNR = 0.

Chip-specific (`I`) tests and differences:
- L151: no calibration (no `B` words); "ready" is ADONS, and every SQRx write is followed by RCNR = 0.
  `E` uses EOCS = 1 (EOC per conversion); EOC clearing by writing 0 is tested with EOCS = 0. `G` checks that
  DR keeps channel 1, RCNR stays 0 while OVR = 1, SWSTART is ignored while OVR = 1, and recovery. `H` stops
  continuous conversions by rewriting SQR5 (the L1 has no ADSTP) and powers off (ADONS = 0). `I`: freeze
  mode (DELS = 001: the next conversion waits for a DR read, or for EOC cleared by writing 0, seen on STRT);
  8-bit left alignment (half-word basis, bits 15:8), 6-bit left (byte basis, bits 7:2), 12-bit left;
  PDI = 1. RES, SCAN, DELS, PDI and SMPRx are written with ADON = 0, so the ADC is powered off around them.
- L0x3: ADVREGEN set by software in `A`; calibration with EOCAL, DR[6:0] = CALFACT and CALFACT forcing
  while ADEN = 1 (`B`). No sequencer registers: `E`/`F` use SCANDIR = 1, i.e. order 5, 3, 1 (word names say
  so); `I` adds SCANDIR = 0 (1, 3, 5), RES 8-bit and 6-bit left, OVRMOD = 1, WAIT mode, AUTOFF (no ADRDY,
  conversion still works), and ADVREGEN = 0 followed by ADEN = 1 setting ADVREGEN again.
- U575: VDDA validated (PWR_SVMCR.ASV) before use; DEEPPWD = 0, ADVREGEN = 1, LDORDY (`A`); calibration with
  ADCALLIN = 1 and the factor read through CAPTURE_COEF / CALINDEX / CALFACT2 (`B`); PCSEL set for each
  channel; configuration written with ADEN = 1. `G` waits for OVR with the 8-stage DR FIFO. `I`: DR FIFO
  (5, 1, 3 converted unread, then read in order), RES encodings 01 (12-bit) and 11 (8-bit), LSHIFT = 2
  (14-bit data in bits 15:2), AUTDLY, and DEEPPWD = 1 clearing ADVREGEN and LDORDY.
- PY32F030: no ADRDY, no ADDIS, no regulator; ADEN is "rs", so the ADC is calibrated once before the first
  enable and stays enabled to the end (`H` stops with ADSTP only). CCSR CALON / CALFAIL after calibration.
  Order by SCANDIR only (as L0x3). `I`: SCANDIR = 0, OVRMOD = 1, WAIT mode, 12-bit left alignment, and a
  write of 0 to ADEN leaving the ADC enabled. Resolution is not tested (see item 33).

Not tested because the manual calls the write forbidden or gives no defined result: ADSTART with ADEN = 0
(RM0367 §14.3.7 p.311, RM0456 §33.4.10 p.1283, PY32F030_RM §14.10.3 p.151 note); SWSTART with ADONS = 0 or
RCNR = 1 on L151 (§12.15.3 p.294); ADCAL or CFGR1/CFGR2 writes with ADEN = 1 on L0x3 (§14.3.7 p.311).

| chip | ADC clock | pins (analog) | DMA |
|---|---|---|---|
| L151 | HSI 16 MHz / 4 = 4 MHz (ADC_CCR.ADCPRE = 10, the ADC clock is always HSI); CPU on MSI 2.1 MHz, DELS = 011 | PA1, PA3, PA5 (MODER = 11; RM0038 Table 41 p.196-197) | DMA1 channel 1 (Table 55 p.255) |
| L0x3 | PCLK/2 (CKMODE = 01, about 1 MHz from MSI), LFMEN = 1 | PA1, PA3, PA5 (datasheet; MODER = 11, also the reset state) | DMA1 channel 1, DMA_CSELR.C1S = 0000 (RM0367 §11.3.2 Table 51 p.266, §11.6.7 p.285) |
| U575 | HCLK = MSIS 4 MHz (RCC_CCIPR3.ADCDACSEL = 000), PRESC /1 | datasheet; no GPIO write (analog is the reset state, §13.4.1 p.633) | GPDMA1 channel 0, REQSEL = 0 = adc1_dma (RM0456 Table 137 p.687), word to word, BNDT = 12 bytes, LLR = 0 |
| PY32F030 | PCLK = HCLK = HSISYS after reset (CKMODE = 0000) | PA1, PA3, PA5 (datasheet; MODER = 11, also the reset state) | DMA channel 1, SYSCFG_CFGR3.DMA1_MAP = 00000 = ADC (§10.1.3 p.95-97, 表 11-3 p.103) |

### What the manuals left unclear (continued)

20. **L151, meaning of EOC with EOCS:** ADC_SR (§12.15.1 p.290) describes EOC = 1 as "conversion complete
    (EOCS = 0), or sequence complete (EOCS = 1)", the reverse of ADC_CR2.EOCS (p.295) and §12.11.2 p.284-285
    (EOCS = 1: EOC after each conversion). The firmware follows CR2 and §12.11.2.
21. **L151, 8-bit right-aligned format** is not shown (Fig.44-46 p.276 cover 12-bit and 6-bit left only).
    Only the stated left-aligned forms are tested (half-word basis for 8-bit, byte basis for 6-bit).
22. **L151, "ADC_DR is emptied by reading it or by clearing the EOC bit"** (§12.11.4 p.285): whether DR then
    still reads the old value is not stated; the EOC write-0 test runs with EOCS = 0 and DMA = 0 to stay
    outside that rule. Whether a SWSTART ignored while OVR = 1 stays pending until OVR is cleared is not
    stated either (§12.11.1 p.284 describes the DMA case); the firmware rewrites the sequence after clearing
    OVR, which resets any pending conversion (§12.3.3 note p.270).
23. **L151, freeze mode with EOCS = 1:** the delay is inserted after each sequence when EOCS = 1 (note
    p.280); whether the freeze (DELS = 001) then also applies per conversion is not stated. The freeze test
    uses one channel, CONT = 1, EOCS = 0, and observes STRT.
24. **L151, required delay:** note 3 p.296 asks for 7 or 15 APB cycles of delay depending on the APB/ADC clock
    ratio "if the ADC is the only peripheral". The firmware uses DELS = 011 (15 cycles) everywhere except in
    the freeze test.
25. **L0x3, resolution format:** §14.4.2 p.316 says the result "is always 12 bits wide" with unused LSBs read
    as zero, while Figure 44 p.320 shows 8-bit right-aligned data in bits 7:0 and 6-bit left-aligned data in
    bits 7:2 (as item 16 for C011). The expectations follow Figure 44.
26. **L0x3 and PY32F030 have no arbitrary channel order** (CHSELR bit mask, SCANDIR only: RM0367 §14.3.8
    p.311, PY32F030_RM §14.3.6 p.136-137), so the "5, 1, 3" tests convert 5, 3, 1 (SCANDIR = 1).
27. **L0x3, ADEN right after calibration:** RM0367 has no "four ADC clock cycles" caution (RM0490 and RM0440
    have one); it says only to wait for ADCAL = 0 after EOCAL (§14.3.3 p.306). Not tested.
28. **U575, overrun definition:** §33.4.26 p.1303 sets OVR when a conversion completes with the eight-stage DR
    FIFO full, but ADC_ISR.OVR (§33.6.1 p.1342) is set when a conversion completes "while EOC was already
    set". `I_FIFO_OVR` is therefore "not known"; `G` is written to pass under either reading (it waits for OVR
    and checks the first DR read, channel 1). Whether EOC stays 1 while the FIFO still holds data is not
    stated (`I_FIFO_EOC_AFTER_FIRST_READ`, "not known"). `stop()` therefore reads DR eight times: it first read
    only until EOC = 0, which is the same unstated thing used by the test itself, and left old results in the
    FIFO of any model where a read clears EOC (as Fig.241 p.1304 draws it).
29. **U575, calibration factors:** values after calibration are not given (`B_CALFACT2_IDX0`, "not known").
    Index 1001 is said to be "reset" once a calibration completes (note p.1281); the expectation reads that as
    the Table 309 reset value 0x3000 1100. The "extended calibration mode" exists "on some product versions"
    (p.1281) and is not used.
30. **U575, AUTDLY with the DR FIFO:** §33.4.28 p.1306 says a new conversion waits until DR is read or EOC is
    cleared; how this combines with the eight-stage FIFO is not stated. `I_AUTDLY_OVR` = 0 follows §33.4.28.
31. **U575, analog supply and clock:** PWR_SVMCR.ASV is "mandatory to use the analog peripherals" (§10.10.5
    p.451); what the ADC does without it is not stated. The ADC kernel clock from HCLK needs a ~50 % duty
    cycle (§11.4.13 p.499), so HPRE stays /1. tSTAB, tADCVREG_STUP and the maximum ADC clock are datasheet
    values.
32. **U575, pins:** RM0456 §33.4.2 Table 304 p.1271 lists ADCx_INy without a pin map (the map is in the
    datasheet); GPIO reset state is analog (§13.4.1 p.633), so the firmware writes no GPIO register.
33. **PY32F030, disabling the ADC:** ADC_CR.ADEN is "rs" (writing 0 has no effect, §1 p.18) and there is no
    ADDIS bit; the disable procedure (§14.3.3 p.135) only stops conversions with ADSTP. The manual gives no
    way to set ADEN = 0 again. Consequences: calibration (ADEN = 0 only, §14.3.2 p.135) is done once, before
    the first enable; RESSEL ("only when ADEN = 0", §14.10.4 p.153) and CKMODE (§14.10.5 p.154) cannot be
    changed afterwards, so no resolution test is done. `I_ADEN_AFTER_W0` = 1 records the rs reading.
34. **PY32F030, when CFGR1 may be written:** §14.3.5 p.136 allows ADC_CFGRi writes only with ADEN = 1 and
    ADSTART = 0, while the RESSEL field (p.153) may be written only with ADEN = 0. The firmware writes CFGR1
    only with ADEN = 1 and keeps RESSEL = 00 (its reset value).
35. **PY32F030, calibration clock:** calibration "only supports the system clock as ADC clock" (§14.3.2
    p.135), but CKMODE offers PCLK or HSI with dividers (§14.10.5 p.153-154). The firmware uses CKMODE = 0000
    (PCLK, equal to SYSCLK after reset since HPRE = PPRE = /1, §8.6.3 p.66-67).
36. **PY32F030, data format for 10/8/6-bit:** the alignment table (§14.5.1 p.143) is garbled in the text (rows
    with DATA[9:0], DATA[7:0], DATA[6:0] and extra zero fields), and §14.4.1 p.140 says the result is 12 bits
    wide with zero low bits. Only 12-bit right and left alignment are tested.
37. **PY32F030, ADEN after calibration:** "ADEN cannot be set during 4 ADC clocks after ADCAL is cleared by
    hardware and ADCAL = 1" (§14.3.3 p.135) is self-contradictory as written; since ADEN cannot be cleared,
    an ignored ADEN could not be retried cleanly, so the firmware waits (POSTCAL_DELAY) instead of testing it.
38. **PY32F030, enable without a ready flag:** Fig.14-2 p.135 shows an "8T" setup after ADEN; there is no ADRDY.
    The firmware waits a fixed delay. Fig.14-11 p.146 (wait mode) is captioned with "AUTDLY = 1", a bit this ADC
    does not have; the firmware uses CFGR1.WAIT (bit 14, p.152).
39. **PY32F030, reference voltage:** the ADC chapter names no separate reference input (Fig.14-1 p.134 shows
    only VCCA/VDDA) and its formulas use VCC (§14.8 p.148). The inputs assume VCC = 3.3 V.
40. **PY32F030, overrun flag wording:** ADC_ISR.OVR (§14.10.1 p.149) reads "set when EOC is set, indicating a new
    conversion has completed" in the Chinese text; §14.5.2 p.143 (OVR when a conversion completes while EOC = 1)
    is used.

## Third set: STM32G071, STM32L476, STM32H562

Written the same way, from the reference manuals only, and only compiled.

| chip | firmware | expected results | sources | manual |
|---|---|---|---|---|
| STM32G071 | `g071.c` | `g071.expected.json` (72 words, 3 "not known") | `g071.sources.md` | RM0444 Rev 6 |
| STM32L476 (ADC1) | `l476.c` | `l476.expected.json` (59 words, 4 "not known") | `l476.sources.md` | RM0351 Rev 11 |
| STM32H562 (ADC1) | `h562.c` | `h562.expected.json` (67 words, 3 "not known") | `h562.sources.md` | RM0481 Rev 6 |

Build as above with `-mcpu=cortex-m0plus` (G071), `-mcpu=cortex-m4` (L476) or `-mcpu=cortex-m33` (H562); no warnings
with `-Wall -Wextra` (1.9 to 2.8 KiB). `link.ld` is unchanged. H562 uses the non-secure addresses, TrustZone off.
`one(ch, n)` (L476, H562) uses codes n (EOC) and n + 1 (ADSTART clear); `stop(n)` (H562) uses only n. At reset clocks
the "must not happen" loops make a run take a few seconds on a real L476 (4 MHz).

Chip-specific (`I`) tests and differences from the closest older chip:
- G071 (from C011): the calibration → ADEN window of C011 is not in RM0444, so that test is dropped (item 41). Added:
  WAIT mode; AUTOFF (no ADRDY, conversions still run); DISCEN (one conversion per ADSTART, ADSTART cleared at EOC,
  EOS only after the last); SCANDIR without effect when CHSELRMOD = 1; SQx after the first 1111 ignored; ADVREGEN
  off and on again with CALFACT kept. ADEN needs ADVREGEN = 1 (on L0x3 the hardware sets it).
- L476 (from G431): ALIGN is CFGR bit 5 (G431, H562: bit 15). GPIOx_ASCR must connect each pin to the ADC (L47x/L48x
  only). SYSCLK is MSI 4 MHz. DMA request by DMA_CSELR, no DMAMUX. Added: AUTDLY; OFR1 offset (signed result);
  synchronous clock (CKMODE = 10) with ADCSEL = 00; ASCR bit opened (`I_ASCR_OPEN_CH5`, "not known") and closed.
- H562 (from G431, GPDMA from U575): DR has a three-stage FIFO. With OVRMOD = 0, OVR comes with the *fourth* unread
  result and the first three are read back in order (`G`); three unread results give no OVR, and one read clears EOC
  although data are left (`I_FIFO_*`); with OVRMOD = 1 the FIFO is off and OVR comes with the second. No LDORDY
  flag (unlike U575). Added: AUTDLY; OFR1 with SATEN and OFFSETPOS; synchronous clock (CKMODE = 10).
- L476 and H562 keep G431's four-ADC-cycle ADEN window, CALFACT write, and DEEPPWD clearing ADVREGEN.

| chip | ADC clock | pins (analog) | DMA |
|---|---|---|---|
| G071 | PCLK/2 (CKMODE = 01), HSISYS 16 MHz | PA1, PA3, PA5 (datasheet; MODER = 11, also the reset state) | DMAMUX ch 0 (request 5 = ADC) → DMA1 ch 1 (stated in RM0444 §11.3.2 p.297) |
| L476 | SYSCLK = MSI 4 MHz (RCC_CCIPR.ADCSEL = 11, CKMODE = 00); /256 and HCLK/2 in I | PC0, PC2, PA0 (datasheet; MODER = 11 and GPIOx_ASCR = 1) | DMA1 channel 1, DMA_CSELR.C1S = 0000 (Table 46 p.341) |
| H562 | HCLK = HSI 32 MHz (RCC_CCIPR5.ADCDACSEL = 000, the reset value); /256 and HCLK/2 in I | PA1, PA6, PB1 (datasheet; no GPIO write, analog after reset, §13.4.1 p.627) | GPDMA1 channel 0, REQSEL = 0 = adc1_dma (Table 142 p.680), BNDT = 12 bytes |

### What the manuals left unclear (continued)

41. **G071, ADEN right after calibration:** RM0444 has no "four ADC clock cycles" caution (as L0x3, item 27); ADCAL = 0
    is the only stated condition (§15.12.3 p.384). Not tested; the firmware waits before the first enable. RM0444 does
    ask for ten ADC clocks between ADEN and ADDIS on a fast bus (note p.348); the firmware never comes near that.
42. **G071, same as C011:** resolution format (§15.4.2 p.358 "always 12 bits wide" against Fig.44 p.362; the figure is
    followed, item 16) and CCRDY with the ADC disabled (item 15). That ADSTART is ignored before CCRDY (§15.3.12
    p.355) is not tested, because the time CCRDY takes is not given.
43. **G071, AUTOFF:** ADSTART needs ADEN = 1 (§15.3.7 p.352), so ADEN is set first; what ADEN reads after the automatic
    power-off (§15.6.2 p.366) is not stated and not recorded.
44. **L476, pin without GPIOx_ASCR:** the bit "must be set" (§8.5.12 p.313); what is converted otherwise is not stated.
45. **L476, ADCSEL = 00 with CKMODE = 00** (no clock at all): not stated, not tested. ADCSEL is described as the clock
    of the "ADC interface" (§6.4.28 p.271, as item 12), while §18.4.3 p.507 and Fig.67 p.508 take the synchronous
    clock straight from HCLK; `I_SYNC_CLOCK_CH5` follows the latter.
46. **L476 and H562, CALFACT:** the wording conflict of item 10 is here too (RM0351 p.514 / p.608, RM0481 p.1210 /
    p.1307); only the readback is tested. Deep-power-down loses the calibration (p.512, p.1208), but whether the
    CALFACT register is cleared is not stated; not tested.
47. **H562, DR FIFO:** the OVRMOD = 0 paragraph (§28.4.26 p.1240) says both that data are kept "up to ADC_DR FIFO depth"
    and that the FIFO "is disabled"; ADC_ISR.OVR (§28.6.1 p.1279) is worded as on chips without a FIFO. Fig.272
    p.1241 shows the FIFO working with OVRMOD = 0 and OVR only at the fourth unread result, and Table 279 p.1198
    lists three stages, so the expectations follow the figure. Whether ADSTP empties the FIFO is not stated; the
    firmware reads DR three times after each stop. (RM0456 Fig.241 p.1304 shows the same for U575 with eight stages;
    `u575.c` does not judge by it: its two `I_FIFO_*` flags are "not known", item 28.)
48. **H562, not tested:** SMPTRIG / SWTRIG (SWTRIG "starts" a conversion, p.1216, but may be written only with
    ADSTART = 0, p.1290) and BULB. ADC_OR.OP0 (p.1308) concerns INP0/INN1 only, not channels 1, 3, 5.

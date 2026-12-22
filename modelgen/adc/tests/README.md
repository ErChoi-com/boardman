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

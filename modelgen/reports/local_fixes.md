# Generator load fixes and pair.py recommendations (2026-12-14)

## The user's pair set, after the review fixes (a16d5f0 -> 93401a6)

**Where measured.** Linux, Renode 1.17.0 (`/opt/renode`), the user's `gen/pairs.tsv` (25 rows) and the
user's `dl/`: `dl/svd` and `dl/cmsis-svd-data`. `dl/svd_extra` and the vendor packs are not there, so
nothing that needs them was run. The committed `gen/eval.json` is the user's and was not regenerated.
Evaluate covers 27 chips (the 25 rows and 2 chips that Renode itself loads with ApplySVD). 21 chips
have an NVIC and are load-checked. 17 of those have reference tests, meaning tests that pass on the
shipped model in this Renode. "before" is a16d5f0, the branch as reviewed. "after" is 93401a6.

**Evaluate** (leave-one-out: shipped / found / right class / right name / right interrupt)

| run | shipped | found | type | name | irq |
|---|---|---|---|---|---|
| before (a16d5f0) | 735 | 642 | 558 | 585 | 499 |
| after (93401a6) | 735 | 644 | 571 | 587 | 501 |

Changes per chip:
- stm32f103: type 22 -> 29. GPIOA-G are now STM32F1GPIOPort; the one-word class name is read after
  the device's own part, `STM32F1` of `STM32F103`.
- nxp-k6xf: +4 on found, type and name. mcg, rng, sim and uart0 now get their K6xF_* class, because
  the x in `K6xF` reads as the device's digit. uart0's interrupt is still wrong: the SVD gives it three
  interrupts and no example says which one.
- stm32f0: +1 on every count. can is now STMCAN, not left out.
- stm32l552: type +1, irq -1. flashController is STM32WBA_FlashController, the shipped class. The
  shipped block has no interrupt and the generated one does.
- stm32g0: found -3, name -3, irq -1. spi1-3 had been built as the wrong class (STM32WBA_SPI). They
  are now typed STM32SPI, the right class, but STM32SPI's constructor arguments are unknown, so they are
  left out. flash_ctrl changed from one wrong class to another.

**Load** (hybrid = the shipped repl with its SVD blocks generated): 21/21 -> 21/21.

| | before | after |
|---|---|---|
| left out | 771 | 766 |
| adjusted (references retyped, retargeted or dropped) | 10 | 12 |
| covered (shipped shims a generated block replaces) | 4 | 2 |
| pruned | 0 | 0 |
| yielded to a variant's or board's block | 6 | 6 |

Per chip, left out:
- nxp-k6xf 66 -> 57: MCG, RNG, SIM and UART0-5 now built.
- stm32g0 20 -> 23.
  - spi1-3 are now typed STM32SPI and are unbuildable.
  - DMA1/2 were mistyped as STM32_DMAMUX (named dmamux1/2). They are now STM32G0DMA, which is still
    unbuildable.
  - LPTIM1/2 changed from no class to STM32L0_LpTimer, which is unbuildable.
- r7fa2e1a9 23 -> 24 and r7fa6m5b 53 -> 54. IIC0WU is no longer given RenesasRA_IIC, whose examples
  show a different block. GPT_OPS changed from an unbuildable RenesasRA_GPT to no class (r7fa4m1a too).
- stm32f0 10 -> 9: can is now built.
- stm32wba52 stays at 116, but its LPTIMs changed from no class to STM32L0_LpTimer, which is
  unbuildable.

f746 and f777 keep pwrCsr1. That is the shipped Python shim that answers PWR_CSR1. The generated
`pwr` is now narrowed below it (`<0x40007000, +0x4>`), so it no longer replaces the shim. This is why
covered goes down and adjusted goes up.

**Compare** (the reference tests rerun on the hybrid; still pass / reference)

| chip | before | after | what the lost tests show |
|---|---|---|---|
| nxp-k6xf | 4/7 | **7/7** | was: the board names uart0, which was left out |
| sam4s | 21/21 | 21/21 | |
| stm32f103 | 36/36 | 36/36 | |
| stm32f0 | 6/7 | 6/7 | the ADC test's `adc-channel` command: the class is STM32_ADC, Renode ships STM32F0_ADC |
| stm32f746 | 12/15 | 12/15 | Mbed hello world times out; LTDC; interrupt hooks |
| stm32f4 | 37/47 | 37/47 | see below |
| stm32l071 | 37/66 | 37/66 | see below |
| nrf52840 | 23/47 | 23/47 | see below |
| stm32h7 | 4/65 | 4/65 | see below |
| stm32l552 | 12/32 | 12/32 | see below |
| stm32f777 | 1/3 | 1/3 | no UART output |
| renesas-r7fa6m5b | 0/12 | 0/12 | see below |
| sam_e70 | 0/6 | 0/6 | GEM: no packets received |
| stm32wba52 | 0/5 | 0/5 | U5 SVD for a WBA (see merge_report.md) |
| renesas-r7fa4m1a | 0/2 | 0/2 | no UART output |
| max32652 | 0/1 | 0/1 | the board names gpio2, which is left out |
| renesas-r7fa2e1a9 | 0/1 | 0/1 | the board wires 13 GPIO IRQs to an RA6 GPIO class (E43) |
| total | 193/373 | 196/373 | |

The after column was measured at 93401a6, before ac20feb changed stm32l552's hybrid (sec_adc -> sec_dmamux1); l552's row was not re-run, as its ramn suite floods the logs with RNG_SR reads (RNG is left out).

These are counted only over tests that pass on the shipped model. Eight hybrids are byte-identical
before and after: max32652, nrf52840, r4m1a, sam4s, f4, l071, wba52 and k6xf (before its own fix).
They were run once and their result is carried over.

The fixes before 93401a6 changed no reference test. They make the generated blocks right for reasons
the reference tests do not exercise: the right class, the right DMA target, the shim kept. The
x-in-family reading is the one general fix that came out of the lost tests.

**Causes of the lost tests, and why they are not fixed here.** Each needs data that neither the SVD
nor the catalogue holds, or a structural change.

- **h7, ethernet (30 tests).** The board refers to `ethernet`, a SynopsysDWCEthernetQualityOfService
  registered as three regions. The generator leaves Ethernet_MAC out, so the board does not load (E20).
- **h7, polling a shim (29 tests time out).** The firmware polls PWR (offset 0x18) for a ready bit.
  Renode ships a Python shim there that answers it. The generated STM32_PWR has F4 registers, with a
  layout similarity of 0 to the H7's, and never sets the bit.
- **l071 (29 tests).**
  - STM32L0_RCC has no other example, so its optional `systick`, `rtc` and `lptimer` arguments are not
    set.
  - exti is built without `numberOfOutputLines` and without its NVIC wiring. Renode logs "GPIO number
    14 is out of range".
  - The GPIO ports take h7's `invertedAFPins` and have no `-> exti` links. Their nearest example is
    h7's GPIO, which links to `syscfg#0`. Fewer than half of all STM32_GPIOPort examples link to exti
    directly (H7, F7 and L5 route the lines through syscfg), so LINK_MAJORITY does not add the link.
  - The reset values (`modeResetValue`) are in the SVD but are not read.
  - Either the RCC or the EXTI gap can explain the terminal-tester failures. This was not isolated.
- **nrf52840 (24 tests).** uart0 loses `easyDMA: true`, so the UARTE events at 0x144 and 0x158 go
  unhandled and Zephyr's driver spins. NRF52840_UART has no other example to learn the property from.
- **r7fa6m5b (12 tests, no UART output).** The ICU event numbers come from the RA2 example (SCI0
  `icu@113`; Renode has `icu@0x180`). The SCI frequency is 32 MHz where Renode has 50 MHz. The log
  shows ICU events with no NVIC link.
- **f4 (10 tests).**
  - The SVD splits the Ethernet MAC into MAC, MMC, PTP and DMA blocks. The generated SynopsysEthernetMAC
    takes only MAC's 0x100, and the firmware polls Ethernet_DMA (1 test).
  - Flash erase (3), PWM capture and quadrature decoder (3), and no UART output in the Tock hello world
    and 2 uart-tester tests (3): not diagnosed.
- **l552 (20 tests, all of ramn.robot).** RNG is left out, and its firmware polls RNG_SR. STM32_RNG
  takes a `series`, and no other chip's example uses L5, so the generator cannot vouch for
  `STM32Series.L5`. Renode rejects series that a class does not support (STM32_CRC: E38).
  - In the full run, external-control.robot read 0/12 before and 5/12 after. Both runs had started it at
    the same moment and taken the same fixed TCP port (3344: "Address already in use" or "Connection
    refused"). Rerun alone on each hybrid (`compare.run_suites` with the hybrid in
    place), it passes 12/12 both before and after. The table uses the rerun.
  - nrf52840's 3 losses with "Connection to remote server broken" were rerun alone and still fail.

The RCC's optional arguments were not filled from the catalogue. `classes.json` names STM32H7_RCC's
parameter `nvic`, but Renode 1.17.0's own file sets `systick`, so the names cannot be trusted across
Renode versions. Work stopped here. None of the remaining causes is a general rule over data the
generator has.

**Changes made**
- d932759: a reference with several candidate targets picks by stem, then by the example's target
  address, then by the TrustZone side. h7's ADCs now go to dmamux1. On the cmsis L552, `adc` goes to
  dmamux1, which is now built.
- 3ec9745 and 097ffc7: a generated block replaces a shipped block inside its window only where the
  example it was built from has that register. Otherwise the generated window is narrowed.
- 78adda4 and 287eeee: a library class is refused only where its examples show another block and it is
  merely named like this one, or a class whose examples are this block exists. One-word class names
  (STM32F1GPIOPort) are read after the device's part.
- 93401a6: x as a wildcard in class families.
- 5752ef8: compare gives the runner each test's own time limit. l552's ramn suite has 23 tests, each
  running to 300 s on the hybrid, and the run was killed at the old fixed 900 s per suite.
- e8e8f91 (cores), 3d9cfc4 (SVD sources as data, `gen/sources.json`), caccd0f and 8b42caa (testable
  entry points and 51 tests), f8ccc7c (.gitignore).

**Not run here**
- `dl/svd_extra` and the vendor packs are absent. `validate.py` walks `svd_extra` now, but that walk
  was not exercised on real files.
- The Windows/Renode 1.17.1 figures (362 peripherals, 20 chips) were not reproduced.
- 4 NVIC chips have no reference test: imxrt1064, s32k118, g0 and l151.
- Compare ran two chips at a time on separate Renode copies (4 cores). Timing-sensitive tests (the
  precise-pause suite) may suffer from that. The same setup was used before and after. A suite with a
  fixed TCP port must not run in two copies at once (l552, above).

The sections below are the earlier measurement on the local 19-chip set (commit 3cc0c27 era). Their
corrections are marked in place.

Measured on the local set on Linux with Renode 1.17.0 (`/opt/renode`): 22 pair rows, of which the 19
with an NVIC are load-checked. It differs from the 20 chips in `merge_report.md` because the
Antmicro-hosted SVDs and the vendor packs (`dl/svd`, `dl/svd_extra`) are not available here: nrf52840,
stm32f103 and stm32l552 are paired with cmsis-svd-data files instead, and max32652, s32k118 and
sifive-fe310 have no usable SVD and are left out. Numbers here are therefore not comparable with
the 362-peripheral / 20-chip figures measured on Windows with Renode 1.17.1.

## Loadcheck (hybrid model: shipped repl with its SVD-described blocks generated)

| chip | before (3cc0c27) | after | left out | of which no class | class unbuildable | adjusted | covered | pruned |
|---|---|---|---|---|---|---|---|---|
| imxrt1064 | E00 syntax (`}` of a multi-line block) | LOADS | 76 | 73 | 3 | 0 | 0 | 0 |
| nrf52840 | LOADS | LOADS | 41 | 32 | 9 alternate views | 0 | 0 | 0 |
| nxp-k6xf | LOADS | LOADS | 67 | 64 | 3 | 0 | 0 | 0 |
| renesas-r7fa2e1a9 | LOADS | LOADS | 24 | 23 | 1 | 0 | 0 | 0 |
| renesas-r7fa4m1a | LOADS | LOADS | 50 | 48 | 2 | 0 | 0 | 0 |
| renesas-r7fa6m5b | LOADS | LOADS | 55 | 53 | 2 | 0 | 0 | 0 |
| sam4s | E39 rtc registration (SAM4S_RSTC for RTC) | LOADS | 17 | 14 | 3 | 0 | 0 | 0 |
| sam_e70 | LOADS | LOADS | 25 | 25 | 0 | 0 | 0 | 0 |
| stm32f0 | LOADS | LOADS | 10 | 7 | 3 | 0 | 0 | 0 |
| stm32f103 | E38 crc (series enum) | LOADS | 7 | 5 | 2 | 0 | 0 | 0 |
| stm32f4 | E25 STM32F4_RCC (rtc not STM32F4_RTC) | LOADS | 16 | 8 | 8 | 1 | 0 | 0 |
| stm32f746 | E38 crc | LOADS | 18 | 9 | 9 | 0 | 1 | 0 |
| stm32f777 | E38 crc | LOADS | 22 | 13 | 9 | 0 | 3 | 0 |
| stm32g0 | E38 rng (series enum) | LOADS | 20 | 13 | 7 | 0 | 0 | 0 |
| stm32h7 | E38 adcM1S2 (dmaChannel without dmaPeripheral) | LOADS | 51 | 32 | 19 | 3 | 0 | 0 |
| stm32l071 | E38 adc1 (dmaChannel without dmaPeripheral) | LOADS | 10 | 8 | 2 | 1 | 0 | 0 |
| stm32l151 | E39 flash_gen overlaps flash | LOADS | 10 | 7 | 3 | 0 | 0 | 0 |
| stm32l552 | E38 crc | LOADS | 50 | 35 | 15 | 3 | 0 | 0 |
| stm32wba52 | LOADS | LOADS | 116 | 103 | 13 | 4 | 0 | 0 |

8/19 -> 19/19. Before the coordinator's 3cc0c27 the same set loaded 5/19.

- **left out**: SVD peripherals with no generated block. "No class": no example or library class
  matches. "Class unbuildable": a class was found but the generator cannot supply its required
  constructor arguments (STM32_USB `usbSRAM`, STM32_DMAMUX channel counts, STM32_RNG/CRC `series`
  when no example of that class uses the chip's series, FDCAN message RAM, ...), or (nrf52840) the
  block is an alternate view of an address another block takes. **Correction:** these blocks do not
  stay as Renode ships them in the hybrid model. The hybrid drops the shipped block at every SVD base
  (`compare.hybrid`), so a left-out block is missing from the hybrid, as from a generated-only model.
- **adjusted** (generator changed or dropped something; all listed in `loadcheck.json`):
  - stm32f4: rtc retyped STM32L_RTC -> STM32F4_RTC because `rcc.rtcPeripheral` takes that class
    (the shipped file uses STM32F4_RTC).
  - stm32l071: `adc.dmaPeripheral` retargeted dma -> dma1, the chip's one STM32G0DMA.
  - stm32h7: `adc1/2/3.dmaPeripheral` (and their `dmaChannel`) dropped: the DMAMUX is left out
    (channel counts unknown). The ADCs are built without DMA.
  - stm32l552: `adc/sec_adc.dmaPeripheral` dropped for the same reason; fdcan1 narrowed to its
    registers <0x4000A400, +0x200> so it no longer overlaps the shipped fdcanRAM.
  - stm32wba52: the `-> exti` links of syscfg, rtc, sec_syscfg, sec_rtc dropped: EXTI is left out
    (constructor arguments unknown).
  These 9 dropped references are the generator's own prunes. **Correction:** not every target was a
  block it cannot build. The 4 wba52 links do go to EXTI, which it cannot build. The h7 and l552
  references had a target. h7 has both dmamux1 and dmamux2, and the old code retargeted only when
  the chip had exactly one block of the class. On the cmsis L552 SVD, DMA1/DMA2 had been mistyped as
  STM32_DMAMUX (the class word DMAMUX starts with DMA) and left out as unbuildable. Now DMA1/DMA2 are
  STM32LDMA, and the ADC references point to the chip's dmamux1, which is built. Both are fixed; see
  the section above.
- **covered**: shipped blocks registered inside a generated block's register span, replaced by it
  (f746 pwrCsr1; f777 pwrCsr1, sdMmcSta, timer5: Python shims or a duplicate timer inside the
  SVD's PWR/SDMMC/TIM5 registers).
- **pruned**: references in the shipped file to replaced blocks that `compare.prune_dangling` removed:
  0 on every chip. (Before, `@ none` registrations were taken for dangling references and dropped.)

## What fixed the load failures (no per-chip code)

- Enum values: `_enum_for` takes the chip-spelled member only if an example of the class uses it
  (STM32_CRC accepts F0/F4/WBA only, STM32_RNG F4/F7/H7/L0/L5). **Correction:** otherwise the block is
  not called unbuildable: it keeps the example's value. Renode itself does the same: it ships l071's
  and f777's crc with `STM32Series.F0`.
- Typed references: each reference must point to a block of the class the examples point to. Keep,
  else retype the target via its best example, else retarget to the chip's one block of that class,
  else drop the reference with the properties that never appear without it (dmaChannel).
- Library classes of another family (IMXRT700_* for an RT1064, digits diverging after a shared run)
  and catch-all (Miscellaneous) classes of another series are taken only when an example has the
  same registers at the same offsets. An abbreviation must drop two letters (RTC is not RSTC).
- Overlaps: windows judged against all SVD peripherals (aligned, else exact); shipped blocks inside a
  generated block's registers are replaced, others narrow the generated window.
- `@ none` is a literal; multi-line `@ { }` blocks are read whole; no dependency memory is created
  over a name the platform keeps (l151 `flash`).

## Evaluate (leave-one-out, shipped / found / type / name / irq)

| run | shipped | found | type | name | irq |
|---|---|---|---|---|---|
| before 3cc0c27 | 549 | 480 | 424 | 436 | 359 |
| 3cc0c27 | 640 | 542 | 474 | 486 | 396 |
| now | 640 | 564 | 476 | 506 | 419 |

Per chip, only stm32l552 loses: name 35 -> 34 (found 37, irq 28 unchanged net). The rng block was
found as STM32L5_RCC (wrong class, right name); it is now left out because no other chip's STM32_RNG
uses series L5. Other changes: Renesas ports (r7fa2e1a9 9 -> 16 found, r7fa6m5b 20 -> 32), wba52 rcc
(STM32WBA_RCC), f4 rtc, h7, l071. **Correction:** the Renesas "gains" (+19 found) add nothing to type
(+0). The ports are built as the other family's class (an RA2E1's ports as RenesasRA6_GPIO, an RA6M5's
as RenesasRA2_GPIO), so they are wrong-class finds, not gains. The same holds for h7 pwr as STM32_PWR
and l071 syscfg as STM32_SYSCFG, where Renode ships a memory. "found" counts a block at the right
address whatever its class; only "type" counts it right. In the loadcheck table above, "class
unbuildable" likewise includes blocks given the wrong class and then unbuildable (l552 DMA1/DMA2 as
STM32_DMAMUX), not only right classes missing an argument.

## pair.py (recommendations 2-7 of `svd_audited.md`)

Local samples.json (`validate.py`, not committed): 1928 SVDs, 1837 devices, 1 defective (esp32),
90 superseded; sources 1921 vendor-mirror, 7 community. Pairs: 30 -> 31.

- Coverage rose with containment and the alias bit (r7fa6m5b 33/35 -> 47/47, sam4s 18/21 -> 19/19,
  r7fa2e1a9 16/18 -> 25/25, nrf52840 28/30 -> 30/30).
- stm32h7: STM32H7x5_CM4 -> STM32H753x (the CM4 SVD is rejected for a cortex-m7 repl).
- s32k118: MK11DA5 -> MK11D5WS. Both are Kinetis K11 files for an S32K; doubtful either way.
- New: ut32m0r500 -> STM32F7x (8/10, names 0.75). **False pair**: ut32m0r500 has Gaisler/ARM/CAES
  blocks; STM32F7x has no `<cpu>` so the cpu check cannot reject it, and the CM4 SVDs that outranked
  it before are now rejected. Do not use it.
- Load-checked separately (same code, against the local 19 as examples): stm32h7 with STM32H753x
  LOADS (left out 47, adjusted 3); s32k118 with MK11D5WS LOADS (left out 45); ut32m0r500 LOADS
  (left out 17), which says nothing for a false pair.
- The multi-core union is written as a third tsv column, but `svdrepl` still reads only the first SVD.

## Not verified here
- Source strength for `dl/svd` and `dl/svd_extra` (not present); only cmsis-svd-data was graded.
- The RT798S core0+core1 union on real data (only a synthetic test); the generator does not use it.
- Classes that register without an address (IMXRT700_DmaMux is not a bus peripheral): no longer
  picked for an RT1064, but `classes.json` does not record which classes are bus peripherals, so a
  chip of their own family could still get one at an SVD address. Needs `catalogue.py` to record the
  interfaces (it needs dnfile, not installed here). **Correction:** done. `catalogue.py` records a
  `bus` flag per class (56a5b57), and the generator takes no class flagged as having no plain bus
  registration.
- Runtime behaviour: `compare.py` needs Renode's test binaries, not available here. **Correction:**
  done. `compare.py` runs on Linux (07cb260) and was run on the 17 chips with reference tests (top
  section).

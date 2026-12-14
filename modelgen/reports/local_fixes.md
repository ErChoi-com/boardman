# Generator load fixes and pair.py recommendations (2026-12-14)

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
  block is an alternate view of an address another block takes. These blocks stay as Renode ships them
  in the hybrid model; in a generated-only model they are missing.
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
  These 9 dropped references are the generator's own prunes; each target is a block it cannot build.
- **covered**: shipped blocks registered inside a generated block's register span, replaced by it
  (f746 pwrCsr1; f777 pwrCsr1, sdMmcSta, timer5: Python shims or a duplicate timer inside the
  SVD's PWR/SDMMC/TIM5 registers).
- **pruned**: references in the shipped file to replaced blocks that `compare.prune_dangling` removed:
  0 on every chip. (Before, `@ none` registrations were taken for dangling references and dropped.)

## What fixed the load failures (no per-chip code)

- Enum values: `_enum_for` takes the chip-spelled member only if an example of the class uses it
  (STM32_CRC accepts F0/F4/WBA only, STM32_RNG F4/F7/H7/L0/L5); otherwise the block is unbuildable.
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
uses series L5. Gains: Renesas ports (r7fa2e1a9 9 -> 16 found, r7fa6m5b 20 -> 32), wba52 rcc
(STM32WBA_RCC), f4 rtc, h7, l071. Some new finds are the wrong class (h7 pwr as STM32_PWR, l071 syscfg
as STM32_SYSCFG where Renode ships a memory) and count in found but not in type.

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
  interfaces (it needs dnfile, not installed here).
- Runtime behaviour: `compare.py` needs Renode's test binaries, not available here.

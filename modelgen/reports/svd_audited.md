# SVD audit (swarm svd_*.md re-checked)

Method: `run/audit2/svdcover.py` (run with `python -I`; raw output `cover_all.txt`). Every address a
repl registers a non-`Memory.*` peripheral at (below 0xE0000000, `using` parents followed, `@ { ... }`
multi-registrations and `0x4000_1400`-style numbers included) is checked against each SVD: exact
base, base with the TrustZone secure-alias bit (1<<28) flipped, or inside a peripheral's addressBlock.
"blocks" = repl peripherals with at least one covered address.

| repl | accepted SVD | source strength | verified cover (addr / blocks) | note |
|---|---|---|---|---|
| mimxrt798s | `dl/svd_extra/nxp2/MIMXRT798S_cm33_core0.xml` + `..._cm33_core1.xml` (union) | strong: NXP mcux-soc-svd | core0 64/92 (34/47 blocks), core1 41/92; union 92/92 (47/47) with alias matching; exact-only core0 31/92 | see "RT798S" below; EZHV SVD not accepted as the CPU's SVD |
| imxrt500 | `dl/svd_extra/nxp2/MIMXRT595S_cm33.xml` | strong: NXP mcux-soc-svd | 36/36 (18/18): 13 exact, 13 alias, 10 inside | needs alias + containment |
| cc2538 | `dl/svd_extra/ti/cc2538sf53.svd` | medium: mechanical tixml2svd conversion of TI's CCS TIXML (vendor data, community tool, hand-fixed IRQs) | 13/15 (radio 0x40088000 and bitband 0x22000000 missed; RFCORE_* start at +0x500) | accept as secondary; pin the SHA-256 (a798e5dc...) and the upstream commit |
| renesas-da14592 | `dl/svd_extra/renesas2/DA1459x-00.xml` | medium-strong: Renesas-authored file (Renesas copyright header, CSL-59x SDK) but fetched from an unofficial GitHub mirror; header marks it "Confidential", licence allows use only with Renesas parts | 15/15 | accept for local use; replace with the copy from Renesas' SDK download when available; do not redistribute |
| renesas-r7fa2l1a | `dl/svd_extra/renesas/svd/R7FA2L1AB.svd` | strong (Renesas FSP pack) | 21/33 addr, 20/23 blocks | misses are PFS pin sub-blocks (0x40040840..) and port9 / portMisc / a Python shim |
| stm32h743 | cmsis-svd-data STM32H743x.svd | strong | 72/72 | as swarm |
| stm32h747 | cmsis-svd-data STM32H7x7_CM7.svd | strong | 71/72 (flashController 0x52002000 missing) | STM32H7x5_CM7.svd covers 72/72; same silicon register map, fine as a supplement for FLASH |
| stm32h753 | cmsis-svd-data STM32H753x.svd | strong | 73/73 | as swarm |
| stm32f412 | cmsis-svd-data STM32F412.svd | strong | 46/55 | misses are F4-parent superset blocks the F412 lacks (UART4/5, GPIOI-K, ETH), flash ctrl at 0x1FFFC000 (option bytes), bit-band |
| stm32f429 | cmsis-svd-data STM32F429.svd | strong | 50/53 | misses: flash ctrl 0x1FFFC000, two bit-band regions |
| stm32f042 | cmsis-svd-data **STM32F042x.svd** (swarm picked modm F0x2) | strong | 22/33 | modm F0x2 (30/33) is a family union: its extra hits (TIM6/7, USART3/4, I2C2, TIM15, GPIOD/E) are blocks the F042 does not have and the shared stm32f0.repl over-provisions. Device-exact file is the correct reference |
| stm32f072 | cmsis-svd-data STM32F072x.svd | strong | 30/33 | misses USART5-7 (not on F072; parent superset) |
| stm32l072 | cmsis-svd-data STM32L0x2.svd | strong | 33/34 | miss: flash ctrl 0x1FF80000 |
| atsamd21j17d-aft | cmsis-svd-data ATSAMD21J17D.svd | strong | 8/8 | swarm's 8/11 counted memory |
| atsamd51g19a | cmsis-svd-data ATSAMD51G19A.svd | strong | 4/4 (3 inside) | swarm's 1/6: Python shims are inside OSCCTRL/GCLK |
| sam4s16c / sam4s8b | cmsis-svd-data ATSAM4S16C / ATSAM4S8B | strong | 19/21 / 17/21 | misses are bit-band; 8B also lacks TC3-5 and PIOC |
| kendryte_k210 | cmsis-svd-data Kendryte-Community k210.svd | weak-medium (community) | 3/3 | tiny sample; secondary |
| eos-s3 | none (EOS-S3.svd is a 1-peripheral stub, 1/14) | - | - | swarm right |
| nuvoton_npcx9, polarfire-soc, ut32m0r500, quark-c1000, focaltech_ft9001, gr716, nxp-s32k389 | none | - | - | not re-searched; swarm found no vendor SVD |

## RT798S (svd_nxp2 claims)
- "EZHV SVD covers 88/106": the count is right when memory regions are included (92/92 peripheral
  addresses, 47/47 blocks), but the conclusion is not. The repl models both domains of the chip
  (compute: core0 view; sense: core1 view). Every address core0's SVD misses (SYSCON1, MU1,
  OSTIMER_CPU1, DMA2/3, SAI3, LP_FLEXCOMM17-20, RSTCTL1, I3C3) is in core1's SVD; the union of the two
  CM33 SVDs covers 92/92 too. The EZHV file covers everything only because it is the whole-chip view
  for the EZH-V (RISC-V) coprocessor, whose `<cpu>` is not the repl's cortex-m33. Use core0+core1;
  do not attach the EZHV SVD to the CM33 CPUs.
- "secure alias explains low coverage": verified. The repl registers each peripheral at both
  0x4xxx_xxxx (non-secure) and 0x5xxx_xxxx (secure); SVDs list only one. core0 exact-only = 31/92,
  with bit-28 flip = 61/92, with containment 64/92.

## Recommendations for gen/pair.py (and gen/svdrepl.read_repl)
Applied: 1 in 3cc0c27 (read_repl); 2-7 in pair.py / validate.py, results in `local_fixes.md`.
Not applied: the generator reads only the first SVD of a multi-core union.

1. `read_repl` sees almost nothing on several repls (`gen read_repl sees N` in cover_all.txt:
   mimxrt798s 8/106, imxrt500 0/48, r7fa2l1a 3/37, stm32f412 3/60, stm32h753 1/90, stm32l072 1/38,
   atsamd21j17d 1/11). Causes:
   a. `using "./x.repl"` is resolved against the renode root (`root.parent / m.group(1)`), not the repl's
      own directory, so parents of stm32f412/f429/f042/f072/l072/h753/r7fa2l1a are never read;
   b. multi-registration blocks `@ { sysbus 0x..; sysbus new Bus.BusPointRegistration { address: 0x..; cpu: .. } }`
      leave `addr` None (one entry can have several addresses: keep a list);
   c. numbers with `_` (`0x4000_1400`) fail the `\b` after the hex digits.
   Since pair.py skips repls with < MIN_SHARED addresses, these CPUs are silently dropped.
2. Alias matching: count address a as matched when `a ^ (1 << 28)` is a base, only for Armv8-M
   TrustZone SVDs (`<cpu><name>` CM23/CM33/CM35P/CM55/CM85); name it e.g. `SECURE_ALIAS_BIT = 1 << 28`.
3. Containment: count a repl address inside an SVD peripheral's addressBlock (Python shims, PORT group
   B at +0x80, RSTCTL sub-registers) as a hit for coverage, but not for name agreement.
4. Multi-core: allow a pair to be the union of SVDs whose `<name>` differ only by a core suffix
   (`_cm33_core0` / `_cm33_core1`, `_CM7` / `_CM4`), and reject SVDs whose `<cpu>` differs from the
   repl's cpuType (EZHV for a cortex-m33 repl).
5. Treat `BitBanding` like `Memory.*` (no SVD lists bit-band regions).
6. Prefer the device-exact SVD over a family union when both pass MIN_COVER (stm32f042: F042x not F0x2);
   a family file's extra hits on blocks the part lacks inflate its cover.
7. Record source strength per SVD in samples.json (vendor / vendor-mirror / converted / community) and
   SHA-256, so a weak source (cc2538 tixml2svd, k210 community) can be accepted as secondary but never
   outrank a vendor file.

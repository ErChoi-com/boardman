# SVD matching: imxrt500, mimxrt798s, nxp-s32k389

Scripts: `C:\Users\ernes\renode-sim\run\gather\scripts\svd_cover2.py` (run with `python -I`).
Cover rule: repl `sysbus` / `address:` bases below 0xE0000000, counted covered if the value or value with bit 28 flipped (0x4xxxxxxx <-> 0x5xxxxxxx) is an SVD peripheral baseAddress.
Downloads: `C:\Users\ernes\renode-sim\dl\svd_extra\nxp2\`

## Repl files and `using` parents

- `imxrt500.repl`: no `using`. Bases are dual-mapped: each peripheral at 0x4xxxxxxx and 0x5xxxxxxx.
- `mimxrt798s.repl`: no `using`. Same dual-mapping for peripherals. Two CortexM CPUs (cpu0, cpu1).
- `nxp-s32k389.repl`: `using "platforms/cpus/nxp-s32k388.repl"`. The parent `nxp-s32k388.repl` has no `using`. Only CAN8-11 and SRAM are defined in the 389 file; the rest comes from the 388 parent.

## Results

| Repl | SVD | root / device / cpu | peripherals | cover (exact+alias / repl bases <0xE0000000) |
|---|---|---|---|---|
| imxrt500 | `dl\svd_extra\nxp\svd\MIMXRT595S_cm33.svd` (local) | device MIMXRT595S_cm33 / CM33 | 142 | 26/48 |
| imxrt500 | `dl\svd_extra\nxp2\MIMXRT595S_cm33.xml` (mcux-soc-svd, same bases as local) | same | 142 | 26/48 |
| mimxrt798s | `dl\svd_extra\nxp2\MIMXRT798S_cm33_core0.xml` (= local core0, identical base set) | MIMXRT798S_cm33_core0 / CM33 | 210 | 61/106 (31 exact, 30 alias) |
| mimxrt798s | `dl\svd_extra\nxp2\MIMXRT798S_cm33_core1.xml` | MIMXRT798S_cm33_core1 / CM33 | 111 | 38/106 |
| mimxrt798s | `dl\svd_extra\nxp2\MIMXRT798S_ezhv.xml` | MIMXRT798S_ezhv / not CM33 (EZHV co-processor) | 257 | 88/106 |
| mimxrt798s | union core0 + ezhv (+ core1) | | | 88/106 |
| nxp-s32k389 | none found | | | n/a |

Notes:
- The earlier "2/5" figure predates alias handling. With the 0x4/0x5 flip, core0 covers 61/106.
- The 798S repl is a different core layout from the CM33 SVDs. Coverage is best with core0 plus the EZHV SVD (88/106). EZHV is not a CM33 core, so it is a partial match only for the EZHV part of the repl.
- Uncovered 798S bases (18 in union): memory and flash/SRAM/xspi regions (0x0, 0x580000, 0x8000000, 0x10000000, 0x10580000, 0x20000000, 0x20580000, 0x24100000, 0x24108000, 0x30000000, 0x30580000, 0x34100000, 0x34108000, 0x60000000), plus four small register shims (0x4000001C, 0x40040010, 0x40060070, 0x4006209C). The shims were not checked for containment inside a larger SVD block.
- Uncovered 595S/imxrt500 bases (22 misses): memory regions (0x0, 0x3000000, 0x8000000, 0x10000000, 0x13000000, 0x18000000, 0x20000000, 0x28000000, 0x30000000, 0x38000000), small shims (0x40000010/14, 0x40020010/14/18, 0x50000010/14, 0x50020010/14/18), and 0x40140000 / 0x50140000 (size 0x4000 block, not in the SVD).
- MIMXRT595S: local and mcux-soc-svd files have identical peripheral base sets (80 peripherals for the base-set comparison). The repo file has 142 peripherals in the coverage count, same as local.

## S32K388 / S32K389

- No S32K38x SVD found. Checked:
  - mcux-soc-svd repo tree (GitHub API): no S32K entries at all.
  - kenbell/cmsis-svd tree: no S32K entries.
  - GitHub repo search for "S32K388" / "S32K3 svd": no relevant repos. GitHub code search requires auth (401).
  - Keil S32K3xx_DFP latest is 1.0.1 (deprecated, no S32K388 per NXP community). Local Keil SVDs cover S32K312/314/324/344 only.
  - NXP product page for S32K388: no SVD or RTD download links.
  - NXP community threads say the S32K3 SVD ships inside the RTD / S32 Design Studio package, which was not accessible without an NXP login.
- S32K344 is a different chip. Its SVD covers 53/86 of the 388 base set, but this is not a valid match for the S32K389 repl and is not counted.
- Result: no S32K389 SVD matched. Next step would require the S32 Design Studio / S32K3 RTD package from NXP.

## Downloaded (nxp2)

- `MIMXRT595S_cm33.xml` (9250290 bytes, mcux-soc-svd)
- `MIMXRT798S_cm33_core0.xml` (13357899 bytes)
- `MIMXRT798S_cm33_core1.xml` (8948980 bytes)
- `MIMXRT798S_ezhv.xml` (14243815 bytes)

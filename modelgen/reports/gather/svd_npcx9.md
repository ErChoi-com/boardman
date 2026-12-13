# NPCX9 / NPCX9M6F CMSIS-SVD search

Result: no CMSIS-SVD for the Nuvoton NPCX9 (NPCX9M6F) was found. Cover = 0/60.

Renode model checked: `C:\Users\ernes\renode-sim\renode\renode_1.17.1-portable\platforms\cpus\nuvoton_npcx9.repl` (60 distinct `sysbus 0x...` bases below 0xE0000000).

## Sources checked

- Local `C:\Users\ernes\renode-sim\dl`: no file matching `*NPCX*`. `dl\cmsis-svd-data\data\Nuvoton` has only M051_Series.svd and NUC100_Series.svd. `dl\svd` has no Nuvoton NPCX entry.
- Keil pack index (keil.arm.com): NPCX family is listed only as NPCA121DD and NPCA121DY, in pack NuVoice_ISD_DFP. NPCX9 / NPCX9M6F is not listed.
- OpenNuvoton/cmsis-packs (GitHub): contains Nuvoton.NuVoice_ISD_DFP.1.0.0 through 1.0.23 (and other DFPs). No NPCX9 pack and no NPCX9 SVD.
- OpenNuvoton org (GitHub): no repo mentioning NPCX, NPCX9, or SVD among the first 10 of 299 repos shown; not exhaustively searched.
- Zephyr (npcx9m6f_evb, npcx9.dtsi): devicetree and SoC sources, not an SVD.
- Web search for "npcx9 svd": no SVD result.

## Downloaded (not the NPCX9 target)

- `C:\Users\ernes\renode-sim\dl\svd_extra\nuvoton\NuVoice_ISD_DFP_1.0.23.pack` (1,174,344 bytes, from https://github.com/OpenNuvoton/cmsis-packs/raw/master/Nuvoton.NuVoice_ISD_DFP.1.0.23.pack). Contains `SVD/Nuvoton/NPCA121_v1.svd`: device name `NPCA121_v1`, 27 peripherals. This is NPCA121, a different part, and is not an NPCX9M6F SVD. Not used.
- Archive was read in memory with `python -I` scripts (`scripts\list_pack.py`, `scripts\inspect_svd.py`); nothing was extracted or executed.

## Verification

- Root `<device>` for NPCX9M6F: none (no SVD).
- `<name>`: none.
- Peripheral count: none.
- Cover: 0/60 repl bases below 0xE0000000 match any SVD baseAddress.

## Next options

- Build register definitions from Zephyr `soc/nuvoton/npcx/` and `dts/arm/nuvoton/` (npcx9.dtsi, npcx9m6f.dtsi).
- Use the Renode repl memory map directly (no SVD).

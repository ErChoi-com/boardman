# SVD sources for Renode renesas-r7fa2l1a and renesas-da14592

## renesas-r7fa2l1a -> R7FA2L1AB.svd (already local, no download)
- Path: C:\Users\ernes\renode-sim\dl\svd_extra\renesas\svd\R7FA2L1AB.svd
- Root: <device>, <name> = R7FA2L1AB, version 1.60.00
- Peripherals: 56
- Cover: 21/37 repl bases (below 0xE0000000) match SVD baseAddress
- Unmatched bases are memory regions (0x0, 0x20000000, 0x20004000, 0x40100000) and GPIO pinConfiguration sub-blocks (0x40040120, 0x40040840-0x40040A40, 0x40040D00, 0x4001E03C).
- Note: renesas-r7fa2l1a.repl begins with `using "./renesas-r7fa2e1a9.repl"`; the bases were collected from both files.
- Alternate: R7FA2L209.svd (name R7FA2L209, 48 peripherals, cover 16/37) is a different part and is not the match.

## renesas-da14592 -> DA1459x-00.xml (new download)
- Source: https://github.com/dianyundou/DA14592BLE_CSL (main), file CSL-59x_10.679.2.17/config/embsys/Dialog_Semiconductor/DA1459x-00.xml. Community mirror of Renesas CSL-59x SDK content; file header is copyright Renesas.
- Local path: C:\Users\ernes\renode-sim\dl\svd_extra\renesas2\DA1459x-00.xml (size 748969 bytes)
- Root: <device schemaVersion="1.3">, <name> = DA1459x, version 1.2
- Peripherals: 39
- Cover: 15/25 repl bases match SVD baseAddress. The 10 unmatched bases are all memory regions (ROM 0x0/0x800000/0x900000/0xA00000/0xA02400, QSPI 0x16000000/0x32000000, SRAM 0x20000000, eflash 0x31000000/0x31002400). All 15 peripheral bases are covered.
- No DA14592-specific SVD was found from Renesas, Arm, device.report (403), or GitHub code search. The DA1459x-00.xml is the closest match.

## Not done
- No SVD was run or executed. Files were only read with python -I scripts in C:\Users\ernes\renode-sim\run\gather\scripts\ (repl_bases.py, svd_check.py).
- Raw base lists: run\gather\bases_r7fa2l1a.txt and run\gather\bases_da14592.txt.

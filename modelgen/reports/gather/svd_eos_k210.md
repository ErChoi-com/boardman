# CMSIS SVD coverage: eos-s3 and kendryte_k210

## eos-s3 (QuickLogic EOS S3, Cortex-M4)

Repl: `C:\Users\ernes\renode-sim\renode\renode_1.17.1-portable\platforms\cpus\eos-s3.repl`
Core-private bases excluded: nvic 0xE000E000, dwt 0xE0001000 (2). Candidates: 12.

| Candidate | Source | Root | Device name | Peripherals | Cover |
|---|---|---|---|---|---|
| `dl/svd_extra/misc1/EOS-S3.svd` (4590 B, sha256 5e3f1a41...) | github.com/apparentlymart/rust-eos-s3-pac (svd/EOS-S3.svd, pushed 2020-10-25, unofficial and incomplete per file header) | `<device>` | EOS_S3 (version 0.1) | 1 | **1/12** (packetFifo 0x40002000 only) |

Missing from SVD (11): uart 0x40010000, spt 0x40005C00, adc 0x40005A00, spi 0x40007000, dmaSpi 0x40007400, systemDma 0x4000C000, systemDmaBridge 0x4000D000, systemDmaSram 0x4000F000, ffe 0x4004A000, voice 0x40015000, powerMgmt 0x40004400.

QuickLogic-Corp/qorc-sdk (pushed 2023-06-10): no `.svd` file anywhere in the tree. It has register headers only (e.g. `HAL/inc/eoss3_dev.h`, `HAL/inc/eoss3_hal_*.h`), which could be converted to SVD by hand but are not SVD.

Conclusion: no usable full EOS S3 SVD found. The only SVD is a 1-peripheral stub.

## kendryte_k210 (Kendryte K210, RISC-V)

Repl: `C:\Users\ernes\renode-sim\renode\renode_1.17.1-portable\platforms\cpus\kendryte_k210.repl`
Excluded RISC-V core-private bases: clint 0x02000000, plic 0x0C000000 (2). Candidates: 1.

| Candidate | Source | Root | Device name | Peripherals | Cover |
|---|---|---|---|---|---|
| `dl/cmsis-svd-data/data/Kendryte-Community/k210.svd` (already local, sha256 a129f34a...) | Kendryte-Community set in cmsis-svd-data | `<device>` | K210 (version 1.0) | 34 | **1/1** (uart 0x38000000 = UARTHS) |

Not downloaded: no new K210 SVD was fetched, since the local one already covers the single candidate.

## Notes
- Verification script: `C:\Users\ernes\renode-sim\run\gather\scripts\cover_eos_k210_v2.py`, run with `python -I`.
- Other agents write to the same scripts dir (`svd_check.py` was overwritten during this task), so this script has a distinct name.

# CC2538 SVD (gather result)

- SVD path: C:\Users\ernes\renode-sim\dl\svd_extra\ti\cc2538sf53.svd
- SHA-256: a798e5dc6b852089ff83c1fb3d89bac2d0ed2a5260df66528d873202d16c1192
- Source URL: https://raw.githubusercontent.com/thvdveld/cc2538-pac/main/svd/cc2538sf53.svd (repo: https://github.com/thvdveld/cc2538-pac, path svd/)
- Device name: CC2538SF53 (root <device>, <name>CC2538SF53</name>)
- Peripheral count: 29
- Cover: 12/17 repl `sysbus` bases below 0xE0000000 match an SVD peripheral baseAddress exactly.
  - Misses: ram 0x20000000, rom 0x0, flash 0x200000 (memory regions, not peripherals, expected).
  - Misses: radio 0x40088000 (SVD has RFCORE_FFSM 0x40088500, RFCORE_XREG 0x40088600, RFCORE_SFR 0x40088800); sleepTimer 0x400D5040 (SVD SMWDTHROSC at 0x400D5000 covers it).
  - Peripheral-only cover (excluding memory regions): 12/14. Including containment: 14/17.
- Notes:
  - Not an official TI-published SVD. Upstream README says it was generated from TI Code Composer Studio TIXML descriptors with tixml2svd, and interrupt numbers were corrected by hand.
  - Nothing from the file was executed; analysis used a python -I script at C:\Users\ernes\renode-sim\run\gather\scripts\cover_cc2538.py.
  - Other candidates: cc2538 crate (pipex) also uses a tixml2svd-generated SVD (not downloaded).

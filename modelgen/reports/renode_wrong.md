# Where Renode's own files are wrong (2026-12-22, Renode 1.17.1)

This is a list for reporting upstream later, if our user wants that. Nothing here has been reported.

The fault is in **six files and 45 distinct blocks**, all GPIO ports, and it is the same in all six: EXTI
routing that ignores the chip's port select. The link score (`gen/linksplit.py`) scores 56 blocks, because
it scores `stm32f429.repl` separately, and that file only `using`s `stm32f4.repl` (its 11 ports are F4's).
It counts 55 of the 56 as "Renode wrong": L552's port B also has a link that is our fault, so it counts as
ours.

## GPIO ports and the EXTI port select

**The reference.** In every STM32, EXTI line n is driven by pin n of one port only. The EXTICRx register
chooses the port, a 4-bit field per line (8-bit on G0/L5), with port A at reset.

**What Renode does.** Its files wire every port's pin n to EXTI line n, or wire none. So:
- an edge on PA1 interrupts line 1 even when EXTICR has given line 1 to port B;
- a port with no link interrupts nothing.

**What ours does.** Pin p of port k goes to input (k, p) of the block that holds EXTICR, which passes on only
the selected port.

**Evidence.**
- **The register:** each paired SVD (cmsis-svd-data as in `irq_wiring.md`) has EXTICR1, at the block and
  offset below.
- **The firmware check** (`fw/irq.c`, the PA1/PB1 item) runs on Renode's own `stm32f4.repl`: EXTICR1 gives
  line 1 to port B, PA1 is raised, and line 1 fires. It fails, as `gpio_exti.md` shows.

| Renode file | ports | what the file does | EXTICR1 in the paired SVD | reference manual |
|---|---|---|---|---|
| `stm32f0.repl` | A-F (6) | `[0-15] -> exti@[0-15]` on every port | SYSCFG 0x40010000 + 0x08 (STM32F091x.svd) | RM0091, SYSCFG_EXTICR1-4 |
| `stm32f4.repl` | A-K (11) | `[0-15] -> exti@[0-15]` on every port | SYSCFG 0x40013800 + 0x08 (STM32F469.svd) | RM0090, SYSCFG_EXTICR1-4 |
| (`stm32f429.repl`) | (A-K) | not a fault of its own: it `using`s `stm32f4.repl` | as F4 | RM0090 |
| `stm32g0.repl` | A-F (6) | `[0-15] -> exti@[0-15]` on every port; the EXTI is STM32F4_EXTI, which has no EXTICR (logged unhandled, `class_probe.json`) | EXTI 0x40021800 + 0x60 (STM32G0C1.svd) | RM0444, EXTI_EXTICR1-4 |
| `stm32l071.repl` | A-E, H (6) | `[0-15] -> exti@[0-15]` on every port; `syscfg` is a plain memory, so EXTICR writes change nothing | SYSCFG_COMP 0x40010000 + 0x08 (STM32L0x3.svd) | RM0377, SYSCFG_EXTICR1-4 |
| `stm32l151.repl` | A-H (8) | only port B goes to the EXTI, every pin, plus `PC11 -> exti@11`; ports A and D-H have no EXTI link | SYSCFG 0x40010000 + 0x08 (STM32L15xC.svd) | RM0038, SYSCFG_EXTICR1-4 |
| `stm32l552.repl` | A-H (8) | no port is linked to the EXTI: no pin can interrupt | EXTI 0x4002F400 + 0x60 (STM32L552.svd) | RM0438, EXTI_EXTICR1-4 |

What the right link looks like is in Renode's own `stm32f746.repl` and `stm32h7.repl`: `-> syscfg#k@[0-15]`,
with the SYSCFG selecting the port. Ours does the same.

## Other faults found on the way (not among the 56)

- **`IRQControllers.STM32WBA_EXTI`** (the only class with the G0/C0/WBA register map). Seen in 1.17.1 and
  described in `gpio_exti.md`:
  - rising edges are filed in FPR1 instead of RPR1;
  - RPR1/FPR1 are not cleared by writing 1;
  - writes to IMR1 are dropped;
  - more than 32 output lines throws at construction.
- **`stm32f103.repl` is not wrong:** its STM32F1AFIO selects the port through its `gpioPorts` property
  (checked in Renode at the checkpoint 10 audit).
- **`renesas-r7fa6m5b.repl`, the GPT block.** `[0x0-0x58] -> icu@[0x0C0-0x118]` wires every output to a
  consecutive event. Some of those numbers are not events in Renesas's FSP table for RA6M5 (bsp_elc.h at
  d685696e: none at 0xDA, 0xE3, 0x107 or 0x110). Each output is a channel's signal, as the RA2E1 and RA4M1 files
  number them, so those outputs reach no event, or the wrong one. Not checked further.
- **`stm32wba52` in `gen/pairs.tsv`** is paired with a U5 SVD (STM32U5Gx). That is our pairing, not Renode's
  fault, but it makes every WBA52 comparison a U5 one.

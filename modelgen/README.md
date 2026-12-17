# modelgen: Renode models for parts and chips Renode doesn't ship

Two generators, plain Python scripts run with `python -I` (only the standard library).

## Peripheral stubs from a datasheet register table (`gen/stub.py`)

For a sensor or peripheral with no Renode model: write its register table as JSON
(`gen/stub_examples/lm75.json` shows the format) and generate a model Renode loads.

```powershell
python -I gen/stub.py gen/stub_examples/lm75.json out i2c1
```

I2C/SPI parts become a C# peripheral (`<Part>Stub.cs`, compiled by Renode at load), MMIO blocks a Python
peripheral; both come with a `.repl` snippet. `run/stub/verify.py` generates the examples and reads
them back in headless Renode (set `RENODE` to the Renode folder): every register value must match.

## Chip models from SVD (`gen/svdrepl.py`)

Builds a Renode `.repl` for a microcontroller from its CMSIS SVD: each SVD peripheral is matched to the
most similar block among chips Renode already models, which gives its Renode class, constructor values
and interrupts.

| script | does |
|---|---|
| `gen/catalogue.py` | Renode's peripheral classes from its assemblies -> `gen/classes.json` |
| `gen/validate.py` | indexes downloaded SVDs / ELFs, with source strength and SHA-256 -> `gen/samples.json` (or a path given) |
| `gen/pair.py` | pairs shipped Renode chips with their SVDs -> `gen/pairs.tsv` (or a path given); a third column lists other cores' SVDs |
| `gen/evaluate.py` | leave-one-out: rebuild each shipped chip from its SVD and diff against Renode's file |
| `gen/loadcheck.py` | do the generated models load in Renode; per chip, what was left out, adjusted, covered or pruned (-> `loadcheck.json`) |
| `gen/compare.py` | run Renode's own robot tests on generated vs shipped models |
| `gen/newchip.py` | generate and load chips Renode does not ship (`gen/newchips.json`: SVD, core and memory from the datasheet) |
| `gen/pdfsvd.py` | a minimal SVD from a reference manual's text (`pdftotext -layout`), for a chip with no SVD |
| `fw/` | a bring-up firmware (GPIO, timer, ADC, UART) and `run.py`, which boots it on each new chip's model |
| `svdx/` | extra SVD sources (vendor packs) |
| `run/` | one-off analysis and debug scripts from the evaluation |

State: leave-one-out finds 320 of 362 shipped peripherals with the right class for 286; 6 of 20
generated chips load in Renode (Windows, Renode 1.17.1, with the vendor and Antmicro-hosted SVDs).
On the user's pair set (Linux, Renode 1.17.0, `dl/svd` and cmsis-svd-data, no `svd_extra` or vendor
packs; 2026-12-14) leave-one-out finds 644 of 735 with the right class for 571; 21 of 21 hybrid
models load (766 SVD blocks left out, 14 references adjusted, 2 shipped blocks replaced by the generated
block that covers them and 6 generated blocks yielded to a variant's or board's block, each counted per
chip by `loadcheck.py`); and 196 of 373 reference
tests still pass on the 17 chips that have them (`compare.py`).
The 196/373 was measured at 93401a6, before ac20feb changed stm32l552's hybrid (sec_adc -> sec_dmamux1); l552's row was not re-run: its ramn suite floods the logs with RNG_SR reads (RNG is left out).
Nine chips Renode does not ship (STM32C011, STM32G431, PY32F002A, CH32V003, CH32V203, GD32VF103, RP2040, LPC845,
ESP32-C3) all load; UART output works on 8, timers on 7 and GPIO on 6 (`reports/new_chips.md`), and two of them
work as well from their reference manual's text alone.
Details: `reports/local_fixes.md`. Known gaps: `reports/merge_report.md`, `reports/svd_audited.md`.

## Inputs (not in the repo)

- Renode 1.17.1 portable: https://github.com/renode/renode/releases (set `RENODE`, or unpack to `modelgen/renode/`).
- SVDs: https://github.com/cmsis-svd/cmsis-svd-data and vendor packs, under `modelgen/dl/`.
- Renode's test binaries for `compare.py`: `urls.txt` (all) / `small.txt` (the small ones).

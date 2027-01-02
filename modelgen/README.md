# modelgen: Renode models for parts and chips Renode doesn't ship

Three generators, plain Python scripts run with `python -I` (only the standard library).

## Peripheral stubs from a datasheet register table (`gen/stub.py`)

For a sensor or peripheral with no Renode model: write its register table as JSON
(`../kicad_mcp/data/register_tables/lm75.json` shows the format, `gen/stub_examples/demo_mmio.json` an
MMIO block) and generate a model Renode loads.

```powershell
python -I gen/stub.py ../kicad_mcp/data/register_tables/lm75.json out i2c1
```

I2C/SPI parts become a C# peripheral (`<Part>Stub.cs`, compiled by Renode at load), MMIO blocks a Python
peripheral; both come with a `.repl` snippet. `run/stub/verify.py` generates the examples and reads
them back in headless Renode (set `RENODE` to the Renode folder): every register value must match.

### Register tables in the board export (`kicad_mcp/datasheets/renode_stub.py`)

The generator itself lives in `kicad_mcp/datasheets/renode_stub.py` so the KiCad MCP server can use it when
installed without `modelgen/`; `gen/stub.py` loads it by path and stays a standard-library script.
`export_renode` / `run_firmware` attach a board's I2C/SPI part that Renode has no class for when a
register table matches its part number: the model is generated into the export folder, included by
`board.resc` before the board loads, and placed at the part's strap address or SPI chip select. Tables:
`kicad_mcp/data/register_tables/` (the server's `list(renode_models={})` lists them), the project's
`register_tables/` folder, and the tools' `register_tables` argument. Table keys that serve the export:
`straps` (what each I2C address pin adds for the level it is tied to), `datasheet` (a link on the
manufacturer's own site, written into the generated code's header and the part's `attached` entry; its
site is the table's maker, which settles one part number in two makers' tables), `parts` and
`order_codes` (the part numbers and ordering-code prefixes a board part is matched by); each register
may carry the datasheet `page` it was read from. Access kinds beyond `r` / `w` / `rw` / `w1c` (`w1s`,
`w1t`, `w0c`, `w0s`, `w0t`, `wclr`, `wset`, `rclr`, `rset`) follow SystemRDL's onread / onwrite as
PeakRDL-renode maps them to Renode field modes; the generated C# and Python apply them bit by bit.
Tables are written from a datasheet PDF with the server's `read_datasheet_tables`
(`kicad_mcp/datasheets/pdf_tables.py` finds the tables, `register_draft.py` drafts the registers) and checked with `check(register_table=...)` (`register_check.py`: cited pages,
link, field-by-field comparison with a reference table in which an invented register or field counts
wrong). `tests/test_datasheet_models.py` runs every
shipped model in Renode against its datasheet's values.

## Chip models from SVD (`gen/svdrepl.py`)

Builds a Renode `.repl` for a microcontroller from its CMSIS SVD: each SVD peripheral is matched to the
most similar block among chips Renode already models, which gives its Renode class, constructor values
and interrupts.

| script | does |
|---|---|
| `gen/catalogue.py` | Renode's peripheral classes from its assemblies -> `gen/classes.json` |
| `gen/validate.py` | indexes downloaded SVDs / ELFs, with source strength and SHA-256 -> `gen/samples.json` (or a path given) |
| `gen/pair.py` | pairs shipped Renode chips with their SVDs -> `gen/pairs.tsv` (or a path given); a third column lists other cores' SVDs |
| `gen/evaluate.py` | leave-one-out: rebuild each shipped chip from its SVD and diff against Renode's file; `EVAL_AGAINST=<eval.json>` lists every block that got worse and fails on any not explained in `gen/losses.tsv` |
| `gen/loadcheck.py` | do the generated models load in Renode; per chip, what was left out, adjusted, covered or pruned (-> `loadcheck.json`) |
| `gen/compare.py` | run Renode's own robot tests on generated vs shipped models |
| `gen/newchip.py` | generate and load chips Renode does not ship (`gen/newchips.json`: SVD, core and memory from the datasheet) |
| `gen/parts.py` | a generated chip in files: processor and memory in `<chip>.repl`, each kind of block (timers, ADC ...) in `<chip>/<part>.repl`. `newchip.py`, `adc/build.py` and `nrf/build.py` write their chips so; `inside=timer,dma` or `inside=all` keeps parts in the main file, and `parts.py <chip.repl> inside=...` changes it later |
| `gen/stdata.py` | a chip's interrupts from ST's own per-chip tables (stm32-data-generated) instead of its SVD's |
| `gen/pdfsvd.py` | a minimal SVD from a reference manual's text (`pdftotext -layout`), for a chip with no SVD |
| `adc/build.py` | puts a chip's own ADC in its generated model, from a recipe written from its reference manual (`adc/recipes/`; how to write one: `adc/PROCEDURE.md`; the tests: `adc/tests/`) |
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
Interrupts (2026-12-22, same pair set, fresh inputs, 738 shipped blocks): the right lines on 554, from 494 at
2ad8e4d; with ST's tables read where they exist, the SVD's own declarations otherwise, and names only for blocks
nothing gives a line (`reports/irq_wiring.md`).
STM32L151, G0, G4, L4, H5 and U5, one chip each: ADC1 (with its DMA), and the timer, USART and button interrupts pass
firmware tests written from ST's manuals; on H5 and U5 so does a USART by DMA (`reports/newer_stm32.md`, with what is
not modelled and what does not work). `adc/build.py` is a step of its own: without it a
generated model has the ADC class Renode's own files suggest.
Details: `reports/local_fixes.md`. Known gaps: `reports/merge_report.md`, `reports/svd_audited.md`.

### What a generated model is good for, and what not

- It runs in Renode by hand (`mach create`, `machine LoadPlatformDescription @<chip>.repl`, `sysbus LoadELF ...`). boardman's `create(firmware=...)`,
  `run_firmware` and the bench know only the chips that Renode ships, and refuse a board with another.
- `LOADS` means that Renode takes the file, no more. `newchip.json` has for each chip what was `left_out` and, first in `notes`, what is there and can't
  work: a block on a Renode class of another register layout (an I2C with TIMINGR on the F1's class: no part answers), SysTick without this chip's clock (Renode
  then counts at 419 MHz, so HAL_Delay is far too short), timers at the 10 MHz of the chip they were taken from.
- Not checked, and in no note: a timer's width and the number of interrupt priority bits. They are the SVD's or the nearest shipped chip's, and
  both can be wrong: an STM32F373's TIM2 came out 16 bits wide (the manual: 32), with 3 priority bits (ST's header: 4).

## A whole radio chip (`nrf/`)

Nordic's nRF52840, nRF52833 and nRF54L15 from Nordic's SVDs and a recipe each, Bluetooth radio included: [nrf/README.md](nrf/README.md), result in
[reports/nordic_radio.md](reports/nordic_radio.md). Unlike the chip models above, `run_firmware`, the bench and the co-simulation use these.

## Inputs (not in the repo)

- Renode 1.17.1 portable: https://github.com/renode/renode/releases (set `RENODE`, or unpack to `modelgen/renode/`).
- SVDs, under `modelgen/dl/`. Any chip needs all of those that `gen/pairs.tsv` names, as Renode's own chips are what a new one is compared with:
  `git clone https://github.com/cmsis-svd/cmsis-svd-data` and `git clone https://github.com/modm-io/cmsis-svd-stm32` there (about 1.4 GB), and
  as `dl/svd/<name>` the six of Antmicro's (FE310, MAX32650, NRF52840, STM32F103, STM32L552, S32K118) from their lines in `urls.txt`, unpacked if they end in
  `.gz`. `gen/newchip.py` lists what is missing with its source.
- ST's interrupt tables (optional; used by `gen/stdata.py` when present): https://github.com/embassy-rs/stm32-data-generated
  at commit e299a0ed4cdbf3577948f2332fa239c990e21a24, as `modelgen/dl/stm32-data-generated/`. Without it, or with
  `MODELGEN_VENDOR_TABLES=0`, the generator uses the SVD's interrupts alone; `evaluate.py` then scores against ST's
  tables as an independent check, and says which of the two it ran.
- Renode's test binaries for `compare.py`: `urls.txt` (all) / `small.txt` (the small ones).

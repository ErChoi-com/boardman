# modelgen: Renode models for parts and chips Renode doesn't ship

Two generators, plain Python scripts run with `python -I` (only the standard library).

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

### Register tables in the board export (`kicad_mcp/renode_stub.py`)

The generator itself lives in `kicad_mcp/renode_stub.py` so the KiCad MCP server can use it when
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
(`kicad_mcp/pdf_tables.py` finds the tables, `register_draft.py` drafts the registers) and checked with `check(register_table=...)` (`register_check.py`: cited pages,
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
| `gen/validate.py` | indexes downloaded SVDs / ELFs -> `gen/samples.json` |
| `gen/pair.py` | pairs shipped Renode chips with their SVDs -> `gen/pairs.tsv` |
| `gen/evaluate.py` | leave-one-out: rebuild each shipped chip from its SVD and diff against Renode's file |
| `gen/loadcheck.py` | do the generated models load in Renode |
| `gen/compare.py` | run Renode's own robot tests on generated vs shipped models |
| `svdx/` | extra SVD sources (vendor packs) |
| `run/` | one-off analysis and debug scripts from the evaluation |

State: leave-one-out finds 320 of 362 shipped peripherals with the right class for 286; 6 of 20
generated chips load in Renode. Known gaps and next fixes: `reports/merge_report.md`,
`reports/svd_audited.md`.

## Inputs (not in the repo)

- Renode 1.17.1 portable: https://github.com/renode/renode/releases (set `RENODE`, or unpack to `modelgen/renode/`).
- SVDs: https://github.com/cmsis-svd/cmsis-svd-data and vendor packs, under `modelgen/dl/`.
- Renode's test binaries for `compare.py`: `urls.txt` (all) / `small.txt` (the small ones).

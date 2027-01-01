# Simulating a part Renode has no model of: register tables

Before choosing parts, `list(renode_models={})` says what a simulation can hold: each MCU family
`export_renode` runs (its Renode CPU file and I2C / SPI controllers, from the same list the export uses),
and the I2C / SPI parts with a Renode class or a shipped register table; `list(renode_models={'part':
'STM32F411CEU6'})` looks up one part number.

`export_renode` and `run_firmware` attach an I2C / SPI part with no Renode class when a register table
matches its part number (the same rule as Renode classes: `LM75B` is not `LM75`, `LM75BD,118` is `LM75B`,
and the longest part number a name starts with decides). A table names the part numbers it models
(`parts`) and may list their ordering-code prefixes (`order_codes`); a table that lists them matches no
other ordering code, so `LM75ADP` (NXP's 11-bit LM75A) is not taken for an `LM75`. One part number in
two makers' tables (TI's 9-bit LM75B, NXP's 11-bit one) is settled by the maker the part's `Datasheet`
link or `Manufacturer` field names (each table's maker is its own datasheet link's site; aliases such as
TI are in `kicad_mcp/data/datasheet_hosts.json`); KiCad's `LM75B` symbol links TI's datasheet and gets
TI's table, and a part that names no maker is refused, saying so.
A register table is JSON written from the part's datasheet: its registers with offset, width, reset and
access (`r`, `w`, `rw`; `w1c` / `w1s` / `w1t` and `w0c` / `w0s` / `w0t` for bits a written 1 or 0 clears,
sets or toggles; `wclr` / `wset` for any write; `rclr` / `rset` for bits a read clears or sets, after
SystemRDL as PeakRDL-renode maps it; per register or per field; `reset_bits` for a bit that resets the whole part), the I2C base address and what each
address pin adds (`straps`), and a `datasheet` link; the full format is in `kicad_mcp/datasheets/renode_stub.py`.
A table that would give broken or unreachable code is refused with the reason: a register name that is
not letters, digits and `_`, a hook property that is not a C# property name, a width past 64 bits, an
offset the bus cannot reach (past I2C's one-byte pointer, outside `spi_addr_mask`, past `mmio_size`),
a reset wider than its register, overlapping fields or a field past its register, a value too large for
a C# double, a hook property named like something the generated class already uses (`Math`, `Find`,
`BigEndian`: the reserved names are read from the code templates themselves), and a malformed table
(a register, field or hook that is not a JSON object). The part's model is
generated into the output folder as `<Part>Stub.cs`, which `board.resc` and `run.resc` include before the
board loads, and it is placed like any other part: at its `I2C_ADDR` field, else the table's address plus
its strap pins, or behind its SPI controller's chip-select multiplexer. Its `attached` entry says
`model: register_table` with the table's path and datasheet link. A Renode class always wins over a table.

Tables are read from `kicad_mcp/data/register_tables/` (which parts: `list(renode_models={})`; each
with its datasheet link on the manufacturer's own site and, per register, the datasheet `page` it was
read from, or `no_pages` saying why none can be cited), then the project's `register_tables/` folder next to the root schematic, then
the tools' `register_tables` argument (a `.json` file or folder, or a list of them); a later table for
the same part replaces an earlier one. A register can read a value worked out from
others and from what you set on the part: a hook of kind `formula`, as the INA219's current is its shunt voltage
times its calibration. `properties` names what can be set (the LIS3DH's acceleration in g, the levels outside a
TCA9555), `terms` what several formulas share. A generated model has no interrupt or alert outputs and no
conversion timing. What a table leaves out that you would miss stands under `lacks`, by the pin it belongs to, and
`not_modelled` says it on a board where that pin is connected. `tests/test_datasheet_models.py` checks every shipped
model in Renode against its datasheet (reset values, read-only registers, encodings, pointer), citing
the page of each expected value.

Writing a table from a datasheet PDF: `read_datasheet_tables(pdf, pages?, include_text?)` returns the
PDF's register maps and bit layouts with their pages and captions, a draft table built from them, and
the table format (needs `pdfplumber`); Claude writes the table from that, and `check(register_table=
{table, reference?, pdf?})` validates it, checks that each register's cited page shows its name or
address and that the link is on a manufacturer's site (`kicad_mcp/data/datasheet_hosts.json`), and
compares it field by field with a reference table (say a hand-written one), counting a register or
field the table invents as wrong just as one it lacks. The page check shows only that the page mentions
the register, not that its values were read there: on the shipped tables a register cited on a wrong
page still passes 14% of the time, and a stricter rule refused correct citations (see
`register_check.check_pages`). The draft is a start, not an answer: on the nine datasheets it was built
against it finds every register of each map and invents none, but names, widths, resets and fields
still need checking against the text (wordings it reads are data, in `kicad_mcp/data/register_vocab.json`);
scored with invented fields as wrong, its field ranges are 29% right on INA219 (it splits the shunt
voltage's per-range layouts into 20 fields the register does not have) and 73-96% on the others. On two
datasheets it had not seen (ST LPS22HB, TI ADS1115) it found 23 of 23 registers (25 of 41 fields,
inventing none) and 0 of 4: ADS1115 prints no register map, naming its registers only in section
headings, which the draft does not read.

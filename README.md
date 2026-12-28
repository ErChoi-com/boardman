# Boardman

A KiCad 10 MCP server.

Lets Claude design boards in KiCad 10 end to end: draw a schematic, sync it to a PCB, place and move parts, set net classes and design rules, autoroute with the built-in router (route_board, nothing to install), pour copper, stitch, add keep-outs, build hierarchical schematics with buses and multi-unit parts, make custom symbols and footprints, lint and annotate schematics, edit library tables / symbols / footprint pads, assembly variants, board shapes / cutouts / DXF and SVG import, blind / buried / micro vias, arc tracks, teardrops, differential pairs (net class + DRC rule + coupling / skew check) and length tuning, 3D models and stackup, SPICE simulation, design checks against an intent file (regulator outputs, LED currents, worst case over part tolerances, component stress against derated ratings, signal levels between chips, DC current and IR drop through the copper as drawn), firmware against the board (check_firmware_pins: a CubeMX .ioc, Zephyr devicetree or pins.json checked pin by pin against the schematic) and a simulation of the board (export(renode={...}); create(firmware={...}) starts a C project with the board's own pins, and run_firmware compiles it, or your own Makefile, CMake, PlatformIO or Arduino folder, checks the pins, runs it and returns UART output, LED changes and errors, see [docs/firmware-projects.md](docs/firmware-projects.md); renode debugs one or more chips step by step; cosimulate runs the circuit and the firmware together), trace / via / impedance calculators, panelization and copper thieving, project checkpoints with restore, edit_check (ERC / DRC delta since a checkpoint, optional preview), check, render, export, and build a one-step JLCPCB order package (Gerbers + drill zip, BOM, CPL). A whole design can come in as one compact netlist (design_from_netlist), and finish_board lays it out. Every KiCad launcher app has tools: Gerber viewer, image converter, all calculator panels, drawing-sheet editor, symbol and footprint editors, and the Plugin and Content Manager. Schematic wires are routed around parts (A* on the grid). 49 tools (some 350 operations): tools that share a verb are one family taking one keyword per thing it acts on, e.g. `add(track={...})`, `list(nets={...})`, `set(board_shape={...})`, or several at once, `move(footprint=[{...}, {...}])`; each kind keeps its exact arguments, `tool_help('add.track')` explains one, profiles can load single kinds (`KICAD_MCP_TOOLS=design` or `add.zone`), and the old names (`add_track`, `list_nets`...) still answer calls without being listed.

## Layout

`server.py` is the entry point and `kicad_mcp/` the server, in folders that use each other in one direction only.
[MAP.md](MAP.md) shows the folders and that order, [docs/modules.md](docs/modules.md) what each module and test file does.

## Setup

**Install every dependency first, before running the server or the tests.** The tools call
KiCad, ngspice, Renode and the ARM compiler as programs or libraries; a test that needs one that is
missing fails and names it.

| Needed for | What | Tested with |
|---|---|---|
| everything | KiCad 10: `kicad-cli` and the `pcbnew` Python module | 10.0.9 |
| everything | Python matching KiCad's build (`pcbnew` is compiled for it) | 3.12 on Linux, KiCad's bundled Python on Windows |
| voltage, stress and design checks | ngspice as a shared library (`libngspice`) | 42 |
| `run_firmware`, the end-to-end test | Renode | 1.17.1 |
| the end-to-end, co-simulation and firmware tests (they build their firmware) | ARM GCC (`arm-none-eabi-gcc`) and newlib | 13.2 |
| compiling firmware: new projects and your own folders | the compiler for the chip, see [docs/firmware-projects.md](docs/firmware-projects.md) | ARM GCC 13.2, AVR GCC 7.3.0, CMake, make |
| the tests of other tools' folders (skipped without) | arduino-cli with its `arduino:avr` core, PlatformIO, make, CMake, Ninja | 1.3.1, 6.2.0 |
| ATmega328P / ATtiny85 firmware | Node.js, and avr8js: `python -m kicad_mcp.fwsim` fetches it | 22, 0.21.1 |
| RP2040 / Raspberry Pi Pico firmware | Node.js, and rp2040js: the same command fetches it | 22, 1.4.4 |
| a call stack with arguments and values in `renode` (guessed frames without) | the chip's gdb, or `gdb-multiarch` | 15.0 |
| the tests of `live` (skipped without; Linux only) | `xvfb` | 21.1 |
| the AVR tests (skipped without) | `gcc-avr avr-libc arduino-core-avr` | 7.3.0, 2.0.0, 1.8.6 |
| the RP2040 tests (skipped without; so far run on Linux only) | ARM GCC, CMake, Ninja, and `PICO_SDK_PATH`, `PICO_EXAMPLES_PATH`: checkouts of both; for its USB `TINYUSB_PATH`, a TinyUSB checkout | 2.1.1, 7b6a802 |
| optional: the Freerouting column of `benchmarks/route_bench.py` (archived runner) | Freerouting: Java 21+ and its JAR at `~/.kicad-mcp/freerouting.jar` (or `FREEROUTING_JAR`), or Docker | OpenJDK 21 |
| 3D renders and STEP exports (`check_3d_models` names any part drawn without one) | KiCad's 3D model library: `kicad-packages3d` on Linux, already in the Windows and macOS installers; `KICAD10_3DMODEL_DIR` points at it | 10.0.9 |
| chips of your own (`create(own_chip=...)`, `check(own_chip=...)`, `chips=`) | Verilator and the GNU C++ compiler: `docs/own-chips.md` | 5.020 on Linux |
| such a chip on an FPGA (`stage='fpga'`) | Yosys, nextpnr, and IceStorm for an iCE40 or Project Trellis for an ECP5: `docs/own-chips.md` | 0.33, 0.6, 20230218, 1.4 on Linux |
| the layout of such a chip (`stage='layout'`, `'chip'`); on Windows only inside WSL 2, not tried yet | LibreLane with its GF180MCU or another kit (about 2 GB), git for the makers' files, and KLayout 0.30 or newer: `docs/own-chips.md` | 3.1.1 on Linux |
| tests | `requirements-test.txt` (pytest, playwright) and `coverage` | |

Ubuntu 24.04:

```bash
sudo add-apt-repository ppa:kicad/kicad-10.0-releases && sudo apt update
sudo apt install kicad kicad-symbols kicad-footprints kicad-templates kicad-demos kicad-packages3d ngspice libngspice0 \
  gcc-arm-none-eabi libnewlib-arm-none-eabi python3.12-venv verilator g++ \
  yosys nextpnr-ice40 fpga-icestorm nextpnr-ecp5 fpga-trellis
# Renode: the .deb from https://github.com/renode/renode/releases (renode_1.17.1_amd64.deb)
sudo apt install ./renode_1.17.1_amd64.deb
export KICAD10_3DMODEL_DIR=/usr/share/kicad/3dmodels   # where kicad-packages3d puts the models
# optional: sudo apt install openjdk-21-jre
git clone https://github.com/ErChoi-com/boardman && cd boardman
python3.12 -m venv --system-site-packages .venv          # system-site-packages: so pcbnew imports
.venv/bin/python -m pip install -r requirements.txt -r requirements-test.txt coverage
claude mcp add kicad --scope user -- "$PWD/.venv/bin/python" "$PWD/server.py"
```

On first use KiCad needs its library tables: open KiCad once, or copy `sym-lib-table` and
`fp-lib-table` from `/usr/share/kicad/template/` to `~/.config/kicad/10.0/`.

Windows (PowerShell):

```powershell
git clone https://github.com/ErChoi-com/boardman
cd boardman
& "C:\Program Files\KiCad\10.0\bin\python.exe" -m venv --system-site-packages .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-test.txt coverage
claude mcp add kicad --scope user -- "$PWD\.venv\Scripts\python.exe" "$PWD\server.py"
```

KiCad's Windows install includes ngspice. Renode: the portable build from
https://github.com/renode/renode/releases (tested with 1.17.1), with `RENODE` set to its folder or
executable, or on PATH. ARM GCC: Arm's GNU toolchain (tested with 13.2.rel1) from
https://developer.arm.com/downloads/-/arm-gnu-toolchain-downloads, its `bin` folder on PATH.

The venv is built on KiCad's Python so `pcbnew` imports. Keep `mcp<2`: version 2 renamed FastMCP.

Test bench by hand: `.venv/bin/python -m kicad_mcp.bench <board folder> <firmware.elf>` (Windows:
`.venv\Scripts\python.exe`) opens the board's page in the browser (pins.json beside the ELF is found by
itself), e.g. `python -m kicad_mcp.bench tests/testdata/gamepad/board tests/testdata/gamepad/firmware/gamepad.elf`.
Hold a button on the board picture to press it (shift-click keeps it pressed), drag the thumbstick, set pins
and voltages in the side panel, type into the serial console. On an STM32F042 or F072 a simulated
PC enumerates the board over USB, reads its HID reports and carries a CDC device's serial data; on the other
chips USB isn't simulated. The supply voltage isn't either.

Install every dependency before running the tests, and before reading a failure as a bug: most failures on
a fresh machine are a missing tool. On Linux that includes ngspice (`apt install ngspice libngspice0`; the
simulation, worst-case and stress tests need it; Windows uses the one bundled with KiCad).

Tests: `.venv/bin/python -m playwright install --with-deps chromium` for the visual check (on Windows
without `--with-deps`), then
`.venv/bin/python tests/run_tests.py` (or `pytest`). `test_run_firmware` downloads three of
Renode's own test ELFs (about 1.7 MB) into `~/.kicad-mcp/elf` (or `KICAD_MCP_ELF_DIR`) on first
run. `test_board_e2e` takes the SenseNode-F103 board from its netlist to an order package and a
Renode run, one stage per test (about 15 minutes).

## What a client sees

49 tools, about 88,000 characters of names, texts and arguments, standing for some 350 functions. Most are families: one
keyword per kind, whose value is that kind's arguments, as in `add(track={'board_path': ..., 'points_mm': [[10, 10], [20, 10]],
'net': 'GND'})`. `tool_help('add.track')` gives a kind's whole text. Names from before the families (`add_track`, `list_nets`)
still answer, unlisted. [docs/one-tool-per-job.md](docs/one-tool-per-job.md) says which tools were merged and which stay apart, and why.

- **Several things in one call.** A family takes several kinds, and a list for one kind: `move(footprint=[{...}, {...}])`. They run in
  turn and answer one by one; where files change it is all of them or none.

- **Answers are kept short and lose nothing.** Like rows are sent as a table and like texts as one pattern with its values, which
  takes about 40 percent off a long answer. One is at most 12,000 characters (`KICAD_MCP_ANSWER_CHARS`). What can't fit is shown
  in part, what failed first: `cut` says for each list how much of it is there, with counts by kind, and `read_answer` returns
  the rest, whole, filtered or counted.
- **Fewer tools.** `KICAD_MCP_TOOLS=design` (or groups and names, like `pcb,check`) lists a part of them; `enable_tools` adds
  more later. `KICAD_MCP_SCHEMAS=full` lists every kind with its whole JSON schema in place of a one-line signature, and
  `KICAD_MCP_DOCS=full` the whole texts, for a client that needs them.
- **Firmware.** `renode` is a debugger on simulated chips that stay open between calls: breakpoints on code, variables,
  registers and interrupts, single steps, the call stack, memory, profiles and access traces, snapshots, several chips on one
  link. `bench_open` runs a board to play with, `run_firmware` runs one test from start to end, and `cosimulate` runs the
  board's real circuit in ngspice against its firmware.
- **Simulation.** `simulate` answers with figures when asked (`measure=['rise(OUT)', 'phase_margin(LOOP)']`), over other part
  values, temperatures or many boards within tolerance (`vary`), and does transfer, sensitivity and poles.

## Typical flow

A new board in three calls:

1. `design_from_netlist`: the parts and nets as text, one statement a line. `check_only=True` says what is wrong
   with it before anything is written: every error at once, with the near names for a part, pin or footprint it
   doesn't know. Pins are written as you would say them (`U2.IO2`, any case), `NC: U1.*` covers the pins left over
   (never a supply), a footprint of `-` is the symbol's own.
2. `finish_board`: the fab's limits, a net class the finest pins can take, a board size if you give none, a ground
   pour, then several placements placed and routed side by side; ground is poured on the top too, the labels are
   tidied, DRC is run and the best is kept: nothing open, power copper wide enough for the loads in `intent`, room
   for the labels, then the smallest board (when the size is left to it).
   `layers=4` gives ground and the busiest supply a layer each, `sides="both"` puts parts on the bottom too. `left`
   lists what still needs you. What you have set or placed stays.
3. `fab_package` (or `order_files=True` on `finish_board`). `check_board` before it: it judges the design against the
   currents and voltages you put in `intent`.

By hand, or to change what came out:

1. `create_project`
2. `sch_apply` with place / wire / connect / power_flag ops (or the single-edit tools: `add_symbol`, `label_pin`, ...)
3. `get_netlist`, then `check_board` (write what you meant in `intent.json` first: rail voltages,
   net ranges, LED currents, ADC full scale; `check_board` runs ERC, voltages, design maths,
   worst case, stress, signals, analog and drawing rules against it; once the board is routed it adds DRC and
   the copper check: track / via current and IR drop through the copper as drawn)
4. `set(board_shape={...})`, `sync_pcb_from_schematic`, `set_design_rules` (e.g. `preset="jlcpcb"`), `set_net_class`
5. `place(board=...)`, `auto_place` until now (annealed by default; `constraints` for keep-outs, regions, together / apart / hot parts; footprint rule areas are respected) (then `place_near` for touch-ups, `layout_report` to check), `fit_board_outline`
6. `add_zone` for GND (and inner planes on 4 layers) first, then `route_board`; `tidy_silkscreen`.
   Hand routing: `pcb_apply` with route / via ops. `route_analyze` gives an editable routing plan.
   Or `explore_layouts` (`place=True` to try new placements too): many candidates scored against the layout
   constraints (`get_layout_constraints` shows them; set your own in `intent.json`'s `"layout"` block or
   `boardman_constraints.json`), the best written only with `apply=True` and only if it beats the board.
   `explore_schematic` does the same for a sheet's drawing.
7. `run_drc` (`refill_zones=True` refills first), then `render_3d` (`show=True`) to look at it, then `export_fabrication` (gerbers, drill, pos, ...), `export_bom`, `export_3d`, `export_board_plot` / `export_schematic`

## Conventions

- Millimetres everywhere. KiCad's Y axis points down.
- Pads and pins are written `REF.PAD`, for example `R1.2`.
- Schematic positions snap to the 1.27 mm grid.
- File tools refuse to write a file KiCad has open (they check for KiCad's `~name.lck` file); use the `live` tool on an open board. Set `KICAD_MCP_ALLOW_OPEN=1` to override.
- Live tools need **Preferences > Plugins > Enable KiCad API** (already switched on here) and the board open in the PCB editor. They time out after 5 s if KiCad doesn't answer.

## Speed

- Boards stay loaded between calls (up to 4). A cached board is reused only while the board file and its .kicad_pro are unchanged on disk, so edits by KiCad, kicad-cli or another process force a reload; a tool that fails drops the cache. On KiCad's `video` demo (189 footprints, 8740 tracks) this saves a 0.63 s load per call.
- `pcb_apply` loads and saves once for a whole list of edits (0.24 s save on that board), and writes nothing if any edit fails.
- `run_drc` doesn't refill zones unless asked; DRC itself (kicad-cli, about 1 s) is the slowest common step.
- For a DRC or ERC, kicad-cli gets a settings folder that lists only the libraries the design uses
  (`kicad/lib_config.py`): the same report in about 0.9 s where reading every library took 3.3 s. Your own settings
  are read, never written. `KICAD_MCP_FULL_LIBS=1` turns it off.
- `benchmarks/flow_bench.py` takes four boards from netlist to routed and scores them the same way each time (open nets,
  DRC errors, track length against the shortest possible, ground paths, vias, seconds): run it before and after a
  change to the placer or router.

## Known limits

- `route_pads` draws a direct route with at most one bend. Run `run_drc` after it.
- Freerouting is archived in `kicad_mcp/legacy/freerouting.py` and is no longer a tool: on a 44-part two-layer board it ran
  about 35 minutes and still failed DRC, where `route_board` took 42 s with no errors. That file says how to bring it back.
- Pour planes before `route_board`: the router leaves nets with a zone to the pour and only connects the pads the pour can't reach. Zones added after routing leave those pads unconnected.
- Some stock footprints break fab presets by themselves: the GCT USB4105 USB-C footprint has GND pads 0.194 mm from its own NPTH holes, under the JLCPCB preset's 0.2 mm hole clearance.
- `move_schematic_symbol` drags wires like Eeschema (stubs to labels / power symbols move rigidly, other wires get one bend); it doesn't avoid other symbols when re-drawing, so run `lint_schematic` or `run_erc` after big moves.
- The schematic router routes nets one at a time, short nets first; when some can't be wired it routes the whole job again with those first (up to four rounds, the best kept), and a net still boxed in gets net labels instead of wires (reported as `labelled`, with the reason in `why_labelled`). Wires keep off symbol bodies, Reference / Value text and labels.
- `auto_layout_schematic` draws no wire across another net's wire, except a short hop (the whole wire at most 12.7 mm over a power rail, 10.16 mm over a signal) and the wire a capacitor to ground needs to reach the pin it serves; a net that would cross anything else is a pair of labels. `route_schematic_nets` and `connect_pins` still cross at right angles when that is shorter.
- Schematic re-layout (`tidy_schematic`, `arrange_symbols`, `untangle_labels`, `auto_layout_schematic`) moves whole parts and redraws; it is not copper-kicad-mcp's `sch_tidy` engine, which was not ported.
- Board coordinates and sizes are limited to +-2000 mm (KiCad's 32-bit nanometre range); larger values are refused rather than crashing pcbnew.
- `add_stitching_vias` places nothing unless the net is poured on at least two copper layers.
- `renode`: after a trace of instructions Renode 1.17.1 can't save a snapshot. A chip's part that Renode has no model of is named
  in `not_simulated`, not simulated. A Cortex-M0 has no fault registers, so a crash there shows only where it is.
- `cosimulate` takes many minutes per simulated second while a PWM drives a motor.
- Parts search by LCSC / Digikey stock and price is not included (it needs network access and API keys).
- KiCad's IPC-2581 export can draw an outline of a turned part with width and height swapped, and not the same way each
  time. Seen on courtyard outlines (NodeX with a third of its parts moved to the back), not on pads.
- Teardrops are built by KiCad's own zone refill (kicad-cli DRC with refill), which also refills every other zone;
  track-to-track teardrops are not available from Python.
- V-score panels need rectangular boards. Simulation has no S-parameters.
- `explore_layouts` scores pours but doesn't redraw them, and has no candidate that moves silkscreen off pads
  (`tidy_silkscreen` does that); a pour in a keep-out stays until it is edited.
- `explore_schematic` with nets (auto-layout) refuses a sheet placed more than once; tidying it still works.
- On a sheet as dense as the NodeX example's 100-pin MCU page, auto-layout wires the decaps in a bank by the
  supply pins, but the bank is crowded, some text overlaps, and a cap can still end up joined only by name. The
  drawing check names those caps and the overlapping text; caps a row or two from their pin are within the
  default decap_max and are not named.
- Assembly variant names are kept in the project file under `kicad_mcp`; the per-symbol variant data is KiCad's own.

Code and ideas are adapted from the MIT-licensed [mixelpixx/KiCAD-MCP-Server](https://github.com/mixelpixx/KiCAD-MCP-Server) and [claynicholson/copper-kicad-mcp](https://github.com/claynicholson/copper-kicad-mcp). See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## License

MIT (see LICENSE). Code adapted from other projects keeps its own license; see THIRD_PARTY_NOTICES.md.

Renode models for parts and chips Renode lacks are generated by `modelgen/` (see its README).

Parts for a board can be ranked by `partscore/`, which picks the cheapest part that does the job well from config and dated supplier snapshots (see its README).

### Simulating a part Renode has no model of: register tables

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
the same part replaces an earlier one. A generated model has registers only: no interrupt or
alert outputs, no conversion timing, no values computed from other registers (INA219 current and
power), no saturation at the end of a range (a TMP102 set to 128 C reads -128 C, not 127.9375 C), and
one auto-increment rule (TCA9555 register pairs, the LIS3DH's MS bit and the MCP9808's alert flags are
not modelled); each table's `note` says which. `tests/test_datasheet_models.py` checks every shipped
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

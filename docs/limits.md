# Known limits

What boardman leaves out or does differently than you might expect. Faults are in [known-faults.md](known-faults.md).

- `route_pads` draws a direct route with at most one bend. Run `run_drc` after it.
- Freerouting is not built in: on a 44-part two-layer board it ran about 35 minutes and still failed DRC, where `route_board` took
  42 s with no errors. `export_dsn` and `import_ses` carry a board to it, or another router, and back.
- Pour planes before `route_board`: the router leaves nets with a zone to the pour and only connects the pads the pour can't reach. Zones added after routing leave those pads unconnected.
- Some stock footprints break fab presets by themselves: the GCT USB4105 USB-C footprint has GND pads 0.194 mm from its own NPTH holes, under the JLCPCB preset's 0.2 mm hole clearance.
- `move_schematic_symbol` drags wires like Eeschema (stubs to labels and power symbols go along, other wires are drawn anew with a bend
  or two) and keeps every net: where no way of four does, nothing is written and the answer names the pins. It doesn't avoid other
  symbols' bodies, so run `lint_schematic` after big moves.
- Schematics, boards and libraries that KiCad 6 and 7 wrote are read as they are. The first edit writes the whole project in KiCad 10's
  form, keeps the old files in `outputs/upgrade_backup` and says so (`brought_forward`). A KiCad 5 symbol library (`.lib`) is read and not
  written; a KiCad 5 schematic (`.sch`) has to be saved in KiCad once, as kicad-cli can't convert it.
- The schematic router routes nets one at a time, short nets first; when some can't be wired it routes the whole job again with those first (up to four rounds, the best kept), and a net still boxed in gets net labels instead of wires (reported as `labelled`, with the reason in `why_labelled`). Wires keep off symbol bodies, Reference / Value text and labels.
- `auto_layout_schematic` keeps the gaps in the project's style and draws no wire across another net's wire: a net that
  finds no way within them is named instead (`now_named` in the answer of `redraw_schematic`). Defaults: 2.54 mm between
  parts (`min_clearance`) and between wires of two nets side by side (`wire_gap`), 1.27 mm round any text (`text_gap`), no
  crossings (`max_crossings`). The drawing check fails a sheet below them. `set_schematic_style` changes them.
  `route_schematic_nets` and `connect_pins` still cross at right angles when that is shorter.
- `tidy(redraw=...)` (`redraw_schematic`) draws a whole project afresh by those rules and writes nothing unless KiCad's
  netlist stays the same. A chip whose pins have no room for what hangs on them is drawn longer, as a copy in the project's
  own library (`stretched.kicad_sym`) with the same pins and footprint. A chip of several units (an FPGA in banks) is not
  drawn longer yet, so more than about four capacitors on one of its pins can end up further away than `decap_max`.
- Schematic re-layout (`tidy_schematic`, `arrange_symbols`, `untangle_labels`, `auto_layout_schematic`) moves whole parts and redraws; it is not copper-kicad-mcp's `sch_tidy` engine, which was not ported.
- Board coordinates and sizes are limited to +-2000 mm (KiCad's 32-bit nanometre range); larger values are refused rather than crashing pcbnew.
- `add_stitching_vias` places nothing unless the net is poured on at least two copper layers.
- `renode`: after a trace of instructions Renode 1.17.1 can't save a snapshot. A chip's part that Renode has no model of is named
  in `not_simulated`, not simulated. A Cortex-M0 has no fault registers, so a crash there shows only where it is.
- What the simulated chips lack: a DAC, comparators, and SPI as a slave, on every STM32; the ADC of an F4, F7 and H7; USB and the RTC of an F103; on Nordic's chips QDEC, NFC,
  COMP and the nRF54L15's SAADC; an RP2040's second core and its RTC's alarm. `run_firmware` names in `not_modelled` what of these your pin file uses. Faults seen in what is there:
  [docs/known-faults.md](known-faults.md).
- `cosimulate` takes many minutes per simulated second while a PWM drives a motor. Its `engine='live'` runs at about real time, with values
  that are close to ngspice's and not the same ([docs/live-cosim.md](live-cosim.md)).
- Parts search by LCSC / Digikey stock and price is not included (it needs network access and API keys).
- KiCad's IPC-2581 export can draw an outline of a turned part with width and height swapped, and not the same way each
  time. Seen on courtyard outlines (NodeX with a third of its parts moved to the back), not on pads.
- Teardrops are built by KiCad's own zone refill (kicad-cli DRC with refill), which also refills every other zone;
  track-to-track teardrops are not available from Python.
- V-score panels need rectangular boards. Simulation has no S-parameters.
- `explore_layouts` scores pours but doesn't redraw them, and has no candidate that moves silkscreen off pads
  (`tidy_silkscreen` does that); a pour in a keep-out stays until it is edited.
- `explore_schematic` with nets (auto-layout) refuses a sheet placed more than once; tidying it still works.
- Assembly variant names are kept in the project file under `kicad_mcp`; the per-symbol variant data is KiCad's own.

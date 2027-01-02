# Using boardman

What the tools do, the usual order, and what to know while working. What they can't do is in [limits.md](limits.md).

## What it can do

- **Schematics:** draw one, hierarchical ones with buses and multi-unit parts too; lint and annotate. Wires are routed around parts (A* on
  the grid). Assembly variants.
- **Libraries:** make custom symbols and footprints; edit library tables, symbols and footprint pads.
- **Boards:** sync the schematic to a PCB, place and move parts, set net classes and design rules, route with the built-in router
  (`route_board`, nothing to install; it is [copper-kicad-mcp's](../THIRD_PARTY_NOTICES.md), changed here), pour copper, stitch, add keep-outs.
  Board shapes, cutouts, DXF and SVG import, blind, buried and micro vias, arc tracks, teardrops, 3D models and stackup, panelization
  and copper thieving.
- **Fast signals:** differential pairs (net class + DRC rule + coupling / skew check) and length tuning.
- **Design checks** against an intent file: regulator outputs, LED currents, worst case over part tolerances, component stress against
  derated ratings, signal levels between chips, DC current and IR drop through the copper as drawn. SPICE simulation.
- **Firmware against the board:** `check_firmware_pins` compares a CubeMX .ioc, Zephyr devicetree or pins.json pin by pin with the schematic.
- **Firmware on the board:** `create(firmware={...})` starts a C project with the board's own pins. `run_firmware` compiles it, or your own
  Makefile, CMake, PlatformIO or Arduino folder, checks the pins, runs it and returns UART output, LED changes and errors: see
  [firmware-projects.md](firmware-projects.md). `renode` debugs one or more chips step by step, `cosimulate` runs the circuit and the
  firmware together, `export(renode={...})` writes the simulation of the board.
- **Your own chips** in Verilog: see [own-chips.md](own-chips.md). A Nordic microcontroller with other figures, or blocks of your own in C#:
  [chip-configs.md](chip-configs.md).
- **Calculators:** trace, via and impedance, and all of KiCad's calculator panels.
- **Going back:** project checkpoints with restore; `edit_check` tells the ERC / DRC difference since a checkpoint, with an optional preview.
- **Order files:** check, render, export, and a one-step JLCPCB order package (Gerbers + drill zip, BOM, CPL).
- **KiCad's other apps** have tools too: Gerber viewer, image converter, drawing-sheet editor, symbol and footprint editors, and the Plugin
  and Content Manager.

A whole design can come in as one compact netlist (`design_from_netlist`), and `finish_board` lays it out.

There are about 50 tools (some 360 operations): tools that share a verb are one family taking one keyword per thing it acts on, e.g. `add(track={...})`,
`list(nets={...})`, `set(board_shape={...})`, or several at once, `move(footprint=[{...}, {...}])`; each kind keeps its exact arguments, `tool_help('add.track')` explains one, profiles can load
single kinds (`KICAD_MCP_TOOLS=design` or `add.zone`), and the old names (`add_track`, `list_nets`...) still answer calls without being listed.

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
   `layers=4` gives ground and the busiest supply a layer each, `sides="both"` puts parts on the bottom too. `left` lists what still needs you, `try` what to change
   when connections stay open (a net class of thinner tracks, closer together, or four layers). What you have set or placed
   stays. `fab` takes another board fab, and every value it goes by can be changed in `options` (`decided` lists them).
   An agent that wants a say reads `placement_guide` first and gives its big choices in `constraints` (which chip to which part of the
   board, which plug to which edge, what needs room); `trouble` says what failed, where and what stood in the way, and a worse layout
   is not written over a better one. `until="place"` stops before the routing.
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
5. `place(board=...)`, or `auto_place` (annealed by default; `constraints` for keep-outs, regions, together / apart / hot parts; footprint rule areas are respected) (then `place_near` for touch-ups, `layout_report` to check), `fit_board_outline`
6. `add_zone` for GND (and inner planes on 4 layers) first, then `route_board`; `tidy_silkscreen`.
   Hand routing: `pcb_apply` with route / via ops. `route_analyze` gives an editable routing plan.
   Or `explore_layouts` (`place=True` to try new placements too): many candidates scored against the layout
   constraints (`get_layout_constraints` shows them; set your own in `intent.json`'s `"layout"` block or
   `boardman_constraints.json`), the best written only with `apply=True` and only if it beats the board.
   `explore_schematic` does the same for a sheet's drawing.
7. `run_drc` (`refill_zones=True` refills first), then `render_3d` (`show=True`) to look at it, then `export_fabrication` (gerbers, drill, pos, ...), `export_bom`, `export_3d`, `export_board_plot` / `export_schematic`

## What a client sees

About 50 tools, some 90,000 characters of names, texts and arguments, standing for some 360 functions. Most are families: one
keyword per kind, whose value is that kind's arguments, as in `add(track={'board_path': ..., 'points_mm': [[10, 10], [20, 10]],
'net': 'GND'})`. `tool_help('add.track')` gives a kind's whole text. Names from before the families (`add_track`, `list_nets`)
still answer, unlisted. [one-tool-per-job.md](one-tool-per-job.md) says which tools were merged and which stay apart, and why.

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

## Conventions

- Millimetres everywhere. KiCad's Y axis points down.
- Pads and pins are written `REF.PAD`, for example `R1.2`.
- Schematic positions snap to the 1.27 mm grid.
- File tools refuse to write a file KiCad has open (they check for KiCad's `~name.lck` file); use the `live` tool on an open board. Set `KICAD_MCP_ALLOW_OPEN=1` to override.
- Live tools need **Preferences > Plugins > Enable KiCad API** and the board open in the PCB editor. They time out after 5 s if KiCad doesn't answer.

## Speed

- Boards stay loaded between calls (up to 4). A cached board is reused only while the board file and its .kicad_pro are unchanged on disk, so edits by KiCad, kicad-cli or another process force a reload; a tool that fails drops the cache. On KiCad's `video` demo (189 footprints, 8740 tracks) this saves a 0.63 s load per call.
- `pcb_apply` loads and saves once for a whole list of edits (0.24 s save on that board), and writes nothing if any edit fails.
- `run_drc` doesn't refill zones unless asked; DRC itself (kicad-cli, 1 to 5 s) is the slowest common step.
- For a DRC or ERC, kicad-cli gets a settings folder whose libraries hold only the parts the design uses
  (`kicad/lib_config.py`): the same report in 0.3 to 0.6 s for a schematic where reading every library took 4 s and more. Your own
  settings are read, never written. `KICAD_MCP_FULL_LIBS=1` turns it off.
- KiCad checks a design once for each state of the files the check reads (`kicad/cli.py`): a second check of the same board, an edit
  tried with `pcb_apply` and the one after it take KiCad's word from before.
- `check_board` has KiCad's DRC and the refill that finds old pours run beside the other checks.
- KiCad's Python never gives back the memory of a board it has read, 6 to 30 MB each: a tool that only looks at a board uses the one that
  is loaded (`load`), not a copy of its own (`read_board`).
- `benchmarks/flow_bench.py` takes four boards from netlist to routed and scores them the same way each time (open nets,
  DRC errors, track length against the shortest possible, ground paths, vias, seconds): run it before and after a
  change to the placer or router. `benchmarks/sch_bench.py` does the same for schematics.

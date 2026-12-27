# Boardman

A KiCad 10 MCP server.

Lets Claude design boards in KiCad 10 end to end: draw a schematic, sync it to a PCB, place and move parts, set net classes and design rules, autoroute with the built-in router (route_board, nothing to install), pour copper, stitch, add keep-outs, build hierarchical schematics with buses and multi-unit parts, make custom symbols and footprints, lint and annotate schematics, edit library tables / symbols / footprint pads, assembly variants, board shapes / cutouts / DXF and SVG import, blind / buried / micro vias, arc tracks, teardrops, differential pairs (net class + DRC rule + coupling / skew check) and length tuning, 3D models and stackup, SPICE simulation, design checks against an intent file (regulator outputs, LED currents, worst case over part tolerances, component stress against derated ratings, signal levels between chips, DC current and IR drop through the copper as drawn), firmware against the board (check_firmware_pins: a CubeMX .ioc, Zephyr devicetree or pins.json checked pin by pin against the schematic) and a simulation of the board (export(renode={...}); create(firmware={...}) starts a C project with the board's own pins, and run_firmware compiles it, or your own Makefile, CMake, PlatformIO or Arduino folder, checks the pins, runs it and returns UART output, LED changes and errors, see [docs/firmware-projects.md](docs/firmware-projects.md); renode debugs one or more chips step by step; cosimulate runs the circuit and the firmware together), trace / via / impedance calculators, panelization and copper thieving, project checkpoints with restore, edit_check (ERC / DRC delta since a checkpoint, optional preview), check, render, export, and build a one-step JLCPCB order package (Gerbers + drill zip, BOM, CPL). A whole design can come in as one compact netlist (design_from_netlist), and finish_board lays it out. Every KiCad launcher app has tools: Gerber viewer, image converter, all calculator panels, drawing-sheet editor, symbol and footprint editors, and the Plugin and Content Manager. Schematic wires are routed around parts (A* on the grid). 49 tools (355 operations): tools that share a verb are one family taking one keyword per thing it acts on, e.g. `add(track={...})`, `list(nets={...})`, `set(board_shape={...})`; each kind keeps its exact arguments, `tool_help('add.track')` explains one, profiles can load single kinds (`KICAD_MCP_TOOLS=design` or `add.zone`), and the old names (`add_track`, `list_nets`...) still answer calls without being listed.

## Layout

```
server.py              entry point (stdio); keeps pcbnew's C++ prints off the MCP channel
kicad_mcp/
  app.py               shared MCP instance, paths, pcbnew helpers, footprint-library lookup
  project.py           create_project, list_projects, open_in_kicad
  board.py             footprints: place / move / rotate / flip / lock / align / distribute / grid,
                       outline (rounded), text, mounting holes, footprint search
  rules.py             net classes (widths, clearances, vias), design rules + fab presets, custom .kicad_dru rules
  routing.py           nets, tracks, route_pads, vias, zones, fill_zones (in a child process), layer count;
                       track and via sizes default to the net class
  specctra.py          export_dsn, import_ses: hand a board to an external autorouter and read its session back
  legacy/              freerouting.py: the archived Freerouting runner (no tool; kept so it can come back)
  guided_route.py      route_board, route_analyze: built-in autorouter; removes dangling stubs afterwards
  _copper/             copper-kicad-mcp's guided/v2 router, vendored unchanged, plus small shims
  pcb_extra.py         keep-outs, list/delete zones, stitching vias, net at point, items in region, via report,
                       bulk track edits, duplicate / array / replace footprints, groups, origins, stackup,
                       board thickness, library footprint info (feature list after mixelpixx)
  board_shapes.py      board outline shapes (rect / rounded / obround / circle / polygon), cutouts, DXF outline
                       import, graphics list / add / delete, dimensions, SVG logos (holes kept), import_board
                       (Altium, Eagle, PADS, CADSTAR, ... through kicad-cli)
  pcb_vias_arcs.py     blind / buried / micro vias, arc tracks, round_track_corners, teardrops
  highspeed.py         net_lengths (length, skew, coupling of diff pairs), add_length_rule; pairs and length
                       groups are routed by route_board's plan (diff_pairs, groups)
  pcb_models_stackup.py  footprint 3D models (list / set / remove), physical stackup read / write
  panelize.py          panelize (mouse bites or V-score, rails, fiducials, tooling holes), add_copper_thieving
  simulate.py          simulate: SPICE netlist from kicad-cli, run in KiCad's ngspice (op / tran / ac / dc / noise) in a child
                       process, optional PNG plot
  check_voltages.py    check_voltages: every net's DC voltage from ngspice (rails from power-net names), flags pins
                       past their chip's supply, caps past their rating, resistors past their package's power;
                       a net a part with no model could set is unknown, and a check on it is not passed
  design_check.py      the board's own rules, from <project>/intent.json: check_design (regulator feedback, LED
                       current, crystal load caps and start-up margin, RC corners, each over its parts' tolerance
                       corners), worst_case
                       (ngspice with every resistor and rail at its worst edge), check_board (ERC + voltages +
                       design + worst case + stress + signals + analog + drawing + DRC + copper in one pass/fail list)
  bus_checks.py        check_design's bus maths: I2C rise time, sink current and bus capacitance per mode (NXP
                       UM10204), the resistor on each USB-C CC pin, D+ / D- followed to the chip, and the USB
                       full-speed pull-up and its rail
  analog_check.py      check_analog: ngspice beyond DC, against the intent's "analog" section: a filter's
                       gain, -3 dB corner, attenuation, peaking and phase over tolerance and temperature,
                       channel matching, noise at a converter's input over a band, what the input
                       protection does across an input sweep, every chip pin during power-up; parts with
                       no model on the path make an item unchecked, never passed
  stress.py            check_stress: the power tree from the netlist (regulators, buck inductor and catch diode,
                       series fuses / beads / FETs / diodes) with the intent's loads, then every power-path part
                       against its derated rating (current, dropout, junction temperature, inductor peak / RMS,
                       ripple current, FET Vgs / Vds, TVS standoff), caps and resistors by ngspice at the rail
                       corners (a part on a net ngspice can't solve is named as unchecked); unknown power-path
                       ratings fail unless waived; a nominal power budget
  explore_core.py      the candidate search engine both sides share: constraint terms (weights, hard limits, fixed
                       rules that can't be switched off), parameters, candidate variants, measurers, scoring,
                       ranking, workers in their own processes, and writing the best candidate after a checkpoint
  explore_pcb.py       explore_layouts: many placement and routing candidates (auto_place seeds, route_board plan
                       variants), each scored on DRC, JLCPCB minimums, unrouted, keep-outs, crossings, spacing,
                       decaps / crystal / connectors, return path, 45-degree bends, switching / analog groups,
                       heat sources, silkscreen, impedance and copper current; get_layout_constraints
  explore_sch.py       explore_schematic: tidy or auto-layout candidates of a sheet, scored on overlaps, crossings,
                       flow direction, caps away from their chip's pins, labels and wire length; a candidate that
                       changes the netlist is never kept, nor one with more unwired parts or decaps joined only by
                       name than the sheet has now
  line_field.py        a small field solution for pair and off-centre track impedances (calculators.py uses it)
  layout_checks.py     check_impedance (routed tracks and the planes along them against impedance targets),
                       check_part_heat (each part's dissipation and junction temperature, hot parts passed to the
                       search)
  signals.py           check_signals: from pin types and each chip's supply: two different inputs of one chip
                       tied together (fails), a driver above what a receiver takes (parts.vin_max, else its
                       supply + 0.3 V: fails), a high level under the receiver's threshold (warns), an open-drain
                       line with no pull-up to a rail (warns); chips with mixed or unknown supplies are listed,
                       not guessed
  copper_check.py      check_copper: each power net and ground solved as a DC resistor network of the copper
                       drawn (tracks and arcs, via barrels, pads, zone fills rastered into sheet cells, thermal
                       spokes), fed from the stress check's power tree and the intent's loads: track / via / spoke
                       current against IPC-2221, IR drop to each load (rail + ground return), open copper, stale
                       zone fills; an unplaced load is put at whichever consumer is worst
  firmware.py          check_firmware_pins: firmware pin map (CubeMX .ioc, Zephyr .overlay / .dts pinctrl and gpios,
                       pins.json) against the schematic: wrong chip, missing / unwired pins, swapped labels, bus
                       roles (SCL on SDA, TX on TX), output contention, floating inputs, unused wired GPIOs;
                       list_renode_models: the MCUs and bus parts a simulation can hold;
                       export_renode: board.repl / board.resc (LEDs and buttons with polarity, bus parts Renode
                       models at their strap address (renode_parts.py), parts with only a register table as
                       generated models, UART terminals, which UART reaches a
                       connector); run_firmware: run an ELF on it headless (Renode from the RENODE env var or
                       PATH) with timed inputs (button presses, text typed into a UART, a sensor's reading):
                       UART text, LED changes, errors
  fw_create.py         create(firmware=...): a firmware project from the schematic, for STM32, ATmega328P / ATtiny85 and RP2040;
                       fw_pins.py decides each pin's use, fw_chips.py has the chips' facts and ST's start-up files
  fw_build.py          compiles a project's folder, whichever tool builds it, and reads errors, sizes and the ELF; fw_tools.py
                       finds the compilers; fw_run.py: run_firmware on a folder
  renode_stub.py       register table (JSON from a datasheet) -> Renode model: C# I2C / SPI peripheral compiled by
                       Renode at load, or a Python MMIO block; standard library only (modelgen/gen/stub.py runs it)
  own_chips.py, silicon/  chips of your own in Verilog: create(own_chip) starts one from examples/chips/, check(own_chip) compiles
                       it with Verilator and runs its tests, and run_firmware / export_renode take it as `chips`:
                       a part on the board, on SPI and plain pins, in step with the firmware. Its stage 'layout'
                       makes gates and a layout of it with LibreLane, checks both, and tests the gates; its stage 'chip' makes the
                       whole chip as a maker takes it, with pads and the maker's own check, and its module for a board. Kit
                       (GF180MCU, SkyWater 130) and maker (wafer.space, Tiny Tapeout) are choices. Stage 'fpga' fits it to
                       an iCE40 or ECP5 FPGA and tests what was fitted, with firmware too (docs/own-chips.md)
  usb_overlay.py       USB on the STM32F042 / F072 in Renode: boardman's own model of the peripheral and of a host
                       (data/renode/*.cs), and what the host saw: descriptors, HID reports by field name, errors.
                       On Linux, `bench_open(usbip=3240)` offers the device to the PC itself instead:
                       `sudo usbip attach -r 127.0.0.1 -b 1-1`, and it is a gamepad or serial port there
                       (docs/usb-real-drivers.md: which systems' own drivers have taken it)
  fwsim.py             firmware for chips Renode has no core for, in a simulator run as a separate Node.js process
                       (data/fwsim/, chip facts in data/chips/): ATmega328P and ATtiny85 on avr8js, RP2040 on
                       rp2040js, which `python -m kicad_mcp.fwsim` fetches once; bench_worker.py puts the board around it for
                       run_firmware, the bench and the co-simulation
  bench.py             bench_open / bench / bench_close: an interactive test bench, the firmware running live in
                       Renode on the board as drawn; press buttons, move a stick or set an ADC voltage, hold a pin,
                       type into a UART, and watch pins, LEDs, PWM duty, a motor behind its transistor and serial
                       output; Renode's missing pull-ups put in by a read hook. bench_web.py serves its page
                       (127.0.0.1 only): the board drawn from the PCB with the controls on the parts
  sch_drawing_check.py drawing rules for check_board: wires through parts, diagonal wires, overlapping parts,
                       sideways power symbols, off-grid pins, overlapping text (a warning), caps joined only by name or parked
                       further than decap_max from the pins they serve (38.1 mm: it catches a cap parked across
                       the sheet, not one a row or two away; `params.decap_max_mm` tightens it), parts with
                       nothing wired to another part, a power symbol or a global label
  edge_check.py        check_edge_connectors: each USB, barrel, RJ45, audio or edge coax socket's mouth on the
                       board edge (the footprint's "PCB Edge" marker, else the body side away from its pads)
  circuit_tests.py     export_board_checks: a small test file that runs check_board, for CI
  property_tests.py    property_tests: generated property tests in three layers, each row naming its template
                       and the mistake it catches; missing part data listed, never passed
  fw_props.py          logic layer (firmware C on this PC, mocked registers) and embedded layer (the ELF in
                       Renode, register snapshots): inputs from the schematic, rules from pins.json, the HID
                       descriptor, the intent's firmware section and `tw-rule:` lines in the source
  circuit_props.py     circuit layer in ngspice from part data (intent parts): USB 4.4-5.5 V and cable, hot-plug
                       peak, inrush charge, tolerances, the intent's temperature range, motor start / flyback,
                       ESD on the USB lines; a failing case is shrunk to the deviations that break it
  hid_report.py        HID report descriptor parser (fields, sizes, logical ranges) for fw_props
  properties.py        the property templates (DiscordBot's, plus catches and shrink): used by the tests and
                       by the generated property layers
  sch_router.py        route_schematic_nets: real schematic wires for whole nets. A* over (grid cell, direction) with
                       costs for length, bends, crossings and hugging parts; multi-pin nets grow as a Prim tree with
                       junctions; short nets first, failed nets first in a new round (rip-up); other nets
                       crossed only at right angles, or not at all for auto-layout; label fallback when
                       boxed in. connect_pins uses it.
  calculators.py       IPC-2221 trace width, trace resistance, via capacity, microstrip / stripline / differential
                       impedance and width for a target impedance (can read the board's stackup)
  _mixelpixx/          mixelpixx's SVG importer, vendored unchanged (its parser feeds import_svg_logo)
  layout.py            auto_place, place_near, fit_board_outline, tidy_silkscreen, layout_report
  placer.py            connectivity-driven placement engine (from copper-kicad-mcp)
  place_anneal.py      auto_place's optimiser: greedy start, then seeded simulated annealing (moves, swaps,
                       rotations) on ratsnest + soft penalties (together / apart / hot); hard keep-outs (also
                       the board's footprint rule areas) and per-part regions are never violated
  cli_tools.py         run_drc, run_erc
  answer.py            what a tool answers, cut to size with the rest kept for read_answer
  compact.py           the short forms of an answer's rows and texts
  verdict.py           how a check ends: passed, failed, or not checked with the reason (never a silent pass)
  finish.py            finish_board: a synced board to one that can be ordered, in one call (placements routed side by
                       side, the best kept)
  fabs.py              the board fabs as data (data/fabs.json): limits, preset, order formats; a project's own
                       boardman_fabs.json beside the board adds one or changes one field by field
  choices.py           what a tool decides by itself as a table of defaults, each changed by name
                       (finish_board options, route_board pour_vias)
  pour_vias.py         route_board: a via of its own for each surface-mount ground pad, down to its pour
  power_widths.py      route_board: track widths from the currents the intent states, and thin stretches widened
                       where there is room
  edge_silk.py         tidy_silkscreen: a part's silk lines that run past the board edge, cut there
  netlist_design.py    design_from_netlist: compact text / JSON netlist (aliases, ranges, @sheets, NC, intent) ->
                       validated hierarchical schematic + ERC + synced board; every error reported at once
  gerber_view.py       Gerber viewer: gerber_info, render_gerbers, compare_gerbers_to_board (own RS-274X / Excellon parser)
  image_convert.py     Image converter: image_to_footprint, image_to_symbol (bitmap -> polygons with holes)
  calculators_more.py  the other calculator panels: regulator divider, attenuators, E-series, colour code,
                       IPC-2221 spacing, fusing current, cable size, wavelength, galvanic corrosion, board classes
  drawing_sheet.py     Drawing sheet editor: create / list / add / edit / remove items, setup, assign to a project
  symbol_editor.py     Symbol editor in place: pins, graphics, units / De Morgan, options, derived symbols
  footprint_editor.py  Footprint editor in place: pads and pad arrays, graphics, courtyard regeneration,
                       attributes, 3D models
  pcm.py               Plugin and Content Manager: list installed, install from .zip, uninstall, repositories,
                       search (network only with allow_network=True)
  schematic.py         add_symbol, pins, wires, labels, label_pin, power, PWR_FLAG, no-connect,
                       junctions, fields, move/delete
  schematic_extra.py   lint_schematic (dangling wires, floating / single-use labels, sheet pin vs label, missing
                       footprints, duplicate / unannotated refs, off-grid), annotate_schematic, add_schematic_text,
                       set_title_block, set_paper
  custom_parts.py      create_symbol (box symbol from a pin list), create_footprint (pads, or row / dual / quad
                       patterns with optional thermal pad); written to project libraries and registered
  sch_units_buses.py   multi-unit parts (add_symbol_units, list_symbol_units, unit pins), buses, bus entries,
                       bus labels (D[0..7], {SDA SCL}), add_bus_fanout
  sch_graphics_variants.py  schematic rectangles / circles / arcs / polylines, assembly variants (KiCad 10 native,
                       per-variant DNP and field overrides, variant BOM), pin types, update symbols from library,
                       bulk field edits
  hierarchy.py         add_sheet, add_sheet_pin, list_sheets, remove_sheet; per-instance references for reused sheets
  fab.py               fab_package: DRC/ERC gate, old copper fills refused, Gerbers + drill zip, BOM and CPL with
                       LCSC numbers and JLCPCB rotation corrections (data/jlc_rotations.json from
                       copper-kicad-mcp), PLACEMENT.txt saying how each part was turned and what to check
  cost.py              record_price / lookup_price (a price file the agent keeps: KICAD_MCP_PRICES, default
                       ~/.kicad-mcp/prices.json; vendors.json suggests where to look), estimate_cost (a board's
                       BOM at a quantity, naming every part with no number, no or stale price, too little stock)
  part_ranking.py      cost(rank=...): partscore/ with prices from that record
  board_repair.py      repair_routing: after an edit, take up the copper DRC finds colliding and route it again
  batch.py             sch_apply / pcb_apply: many schematic or board edits in one call, all-or-nothing
  sync.py              sync_pcb_from_schematic (headless "Update PCB"), get_netlist
  live.py              the live tool: drive a running PCB editor over KiCad's IPC API
  live_edit.py         its items, add, remove and show: copper and text on the open board
  spice_study.py, spice_measure.py  simulate's figures, varied values, tolerances, tf / sens / pz
  cosim_tools.py       cosimulate: cosim.py's circuit and firmware together, kept open between calls
  renode_tools.py      the renode tool; renode_session.py owns its Renode, renode_debug.py looks and steps, renode_trace.py
                       records and sums up, gdb_stub.py answers the toolchain's gdb (127.0.0.1 only), elf_info.py reads the ELF
  families.py          tool families (add, set, list, get, delete, check, export, ...) and their instructions
  exports.py           export_ (any kicad-cli export), export_fabrication, export_board_plot, export_schematic,
                       export_netlist, export_bom, export_library_svg, upgrade_files, run_jobset, render_3d,
                       kicad_version
  pcb_more.py          get_ratsnest, check_courtyard_overlaps, copy_routing_pattern, edit_pad, edit_library_pad (by
                       .kicad_mod path or project 'Lib:Name'),
                       set_items_locked, edit_zone, layer rules, DRC exclusions, net colours, measure_clearance,
                       find_track_crossings, footprint fields / attributes, layer config, board origins, ...
  sch_project_more.py  library tables (list / create / register / remove / re-point), library symbols and
                       footprints (list, inspect, copy, rename, delete, fields, validate, duplicates);
                       schematic queries and edits (one symbol in full, flags, fields,
                       delete / move wires and labels, connectivity at a point, region, layout check, grid snap,
                       replace_symbol, rename_net, unconnected pins, sheet properties, net-class directives,
                       back-annotation from the board)
  sch_nets.py          name_net / name_nets (name a wired net), reconnect_pin (move a pin onto another net),
                       each checked against kicad-cli's netlist and undone when wrong
  recipes.py           MCP prompts: the tool chains for common edits, with the checks between them
  sch_tidy.py          tidy_schematic, arrange_symbols, untangle_labels
  diff_pairs.py        define_diff_pair (net class with pair width / gap + .kicad_dru rule: gap window, width,
                       skew, uncoupled length), list_diff_pairs, check_diff_pairs (measured skew, edge gap,
                       coupling and width against the rule)
  checkpoints.py       checkpoint / list_checkpoints / restore_checkpoint (copies of every design file under
                       <project>/.checkpoints/; a restore is itself undoable), edit_check (ERC/DRC counts by type
                       now vs a checkpoint, what got worse, optional kicad-cli preview)
  sexpr.py             small s-expression reader/splicer
tests/
  TEMPLATE_test.py     start every new test here: copy to test_<feature>.py, pick a property template, fill it in
  quality/properties.py  re-exports kicad_mcp/generated_tests/properties.py (DiscordBot's property templates: idempotent,
                       round_trip, undoes, postcondition, never_crashes, stateful, ..., plus catches);
                       order_independent also tries the reversed order, and a numpy False fails like
                       False. test_quality_properties.py checks every template passes a true rule and
                       catches a false one
  quality/structures.py  the structure template: behaves_like(make, a_set / a_map / a_queue / a_counter(...)) runs
                       random histories against Python's own set, dict, deque, heapq and Counter, with an optional
                       save-and-reopen step; test_quality_structures.py checks the templates themselves
  quality/failures.py, quality/threads.py  what must hold when a save is cut off, one item fails or a call is made
                       again and again, and with several threads at once; both from ErChoi-com/agent-harness, like the
                       current versions of the other two. test_quality_failures.py, test_quality_threads.py check them
  test_survives.py     a drawing sheet's assignment and the price record survive a kill, a full disk and two servers
  test_store_structures.py  library tables, schematic / board / library-symbol fields and net colours answer as a
                       dict and the router's shape index as a set, over random edits and reloads
  conftest.py          fixtures: work (scratch dir), project, board; autouse cwd isolation + "no files written
                       into the repo" check + fresh board cache
  ci_parts.py          CI's parallel parts: deals the test files out by their time (ci_times.json; a file not in it
                       still runs) and checks that the parts together ran every test once. `ci_parts.py plan
                       ubuntu-24.04 5` shows them, `times` renews the times from a run's records
  run_tests.py         runs tests/test_*.py without pytest (fixtures by name, ResourceWarning = error, also
                       when raised in a destructor);
                       `run_tests.py custom_parts -k symbols` to narrow; `pytest tests` also works if installed
  test_explore_core.py, test_explore_pcb.py, test_explore_sch.py, test_layout_checks.py  every term counts
                       exactly its planted mistake and nothing else, fixed limits can't be switched off,
                       constraints layer in order, a term named both hard and soft is refused, and only a better
                       candidate with no hard limit worse than the design has now is written
  test_custom_parts.py generated footprints load, courtyard holds every pad, no pads overlap; generated
                       symbols keep pins on grid, apart and outside the body; hostile patterns refused cleanly
  test_board_shapes.py outlines close with the right area, cutouts are holes, DXF matches its geometry, SVG rings
                       keep holes, dimensions measure in mm, hostile input refused
  test_highspeed.py    routed USB pair coupled with small skew, bus length group within tolerance, DRC clean
  test_place_anneal.py annealed placement keeps every hard constraint (keep-outs, rule areas, regions, locked /
                       keep parts), never longer wiring than greedy, soft constraints pull their way, same seed
                       same board, routes DRC clean, hostile constraints refused, greedy mode unchanged
  test_pcb_vias_arcs.py  vias added iff legal, arcs survive reload, rounded corners stay connected, teardrops
  test_sch_units_buses.py  units of a part are one part (netlist, ERC), every unit pin reachable, buses connect
                       members across sheets, lint accepts bus labels, reused sheets keep units together
  test_sch_graphics_variants.py, test_pcb_models_stackup.py, test_simulate.py, test_calculators.py,
  test_sch_router.py   routed netlist is exactly the requested nets (no shorts, nothing open), no wire touches a body
                       shape, >=95% drawn as wires, routing twice changes nothing, buses crossed never followed
  test_panelize.py     one property test file per module (round trip, undo, reference values, monotonic, DRC)
  test_exports.py, test_pcb_more.py, test_sch_project_more.py, test_sch_tidy.py  the same, for those modules
  test_hierarchy.py    a sheet used 2-3 times: distinct refs per instance, each sheet pin reaches only its copy
                       (kicad-cli netlist), child part placed before or after the copies exist
  test_part_round_trip.py  create_symbol + create_footprint -> registered, kicad-cli loads both, add_symbol,
                       sync puts every pad on its schematic pin's net
  test_diff_pairs.py   measured skew / edge gap match what was routed, a moved half or wrong width is caught,
                       kicad-cli DRC reads the rule and agrees on skew, non-pairs refused
  test_checkpoints.py  restore undoes any mix of edits byte for byte (and is itself undone), damaged checkpoints
                       refused, edit_check flags exactly the type a short (DRC) or a new part (ERC) made worse
  test_firmware.py     every firmware format reads to one pin map, each planted board/firmware mismatch fails
                       naming its pin, the clean design passes silently, Renode board wired as drawn; parts
                       from register tables matched by part number, at their strap address / SPI chip select,
                       and (with Renode) the exported board loads and the LM75B model answers
  test_fw_create.py    boards of 18 chips from schematic to running firmware, through the server too; registers against the
                       reference manuals; what the schematic leaves open, and edits, kept (fw_boards.py draws the boards)
  test_fw_build.py     Makefile, CMake, Arduino and PlatformIO folders compiled and run; planted errors by file and line; what is
                       refused, a missing compiler, a build that hangs
  test_modelgen_stub.py  register-table masks per access type, bad tables refused, generated C# / Python rows,
                       .repl snippets, datasheet link; the MMIO model run as Renode runs it
  test_modelgen_svdrepl.py  modelgen's SVD / .repl readers (derivedFrom, arrays, './' using, multi-address
                       registration, Python scripts) and its prune / rename clean-up on small files
  test_run_firmware.py real ELFs on boards drawn with these tools print / blink / read as Renode's own robot
                       tests expect (hello_world, blinky, INA228); a wrong strap level and the sensor is not found;
                       hello_world still runs with an LM75B modelled from its register table on the bus
  test_usb.py          two unmodified USB drivers enumerated by the simulated host (the gamepad's HID, libopencm3's
                       CDC when LIBOPENCM3 is a built checkout), and the peripheral's register rules one by one
  test_usbip.py        the same two drivers over USB/IP: a client written here, and a stock Linux kernel in QEMU whose own HID,
                       input and cdc-acm drivers take them (with BOARDMAN_LINUX, an unpacked Ubuntu kernel);
                       TinyUSB's serial port, disk and composite HID on an RP2040, the same way
  test_own_chips.py    a chip written in Verilog, on a board with real firmware: no pin change lost, SPI's four modes, faults told
  test_chip_makers.py  the whole chip for each maker: every pin works from pad to pad, the packaged chip on a board with firmware
  test_chip_layout.py  a chip laid out with LibreLane; metal too close, a missing wire and changed gates are found (CI job chip layout)
  test_fpga.py         a chip fitted to FPGAs of two families: it does what its Verilog does, alone and with firmware; what doesn't fit is told
  test_fwsim_avr.py    ATmega328P and ATtiny85: timers, ADC, sleep, watchdog and pins against the datasheet's formulas, an
                       Arduino sketch on its unmodified core, a board in run_firmware, on the bench and with ngspice
  test_fwsim_rp2040.py RP2040 programs built with the unmodified Pico SDK: clocks, PWM, ADC, PIO, UART, watchdog and
                       flash, the boot ROM's arithmetic bit for bit, a Pico board in run_firmware and with ngspice
  test_cosim_rc.py     time on both sides of the co-simulation: a known PWM into an RC filter against its exact solution
  test_bench.py        the gamepad's firmware on the bench sees presses, stick voltages and the stick's push (no
                       false press from a floating pin), drives its rumble motor at the firmware's 60% duty; its
                       page draws the board and only takes same-origin JSON
  test_specctra.py     SES import keeps existing tracks and lock flags; placement block stripped (no part moves)
  test_lint.py         lint finds each planted orphan wire end / floating label / zero-length wire, and no others
  e2e_test.py          schematic -> netlist -> PCB -> route -> zone -> DRC (0 errors) -> render
  pin_transform_test.py  pin positions under all 12 rotation x mirror cases, checked against KiCad's netlist
  smoke_test.py        file-based footprint tools
  rules_batch_test.py  sch_apply (dry run, rollback), net classes, rules, zone fill, DSN export -> DRC 0
  pcb_batch_test.py    pcb_apply (rollback, one save), board cache invalidation, run_drc refill, timings
  layout_test.py       ATtiny85 board: auto_place, place_near, fit outline, tidy silkscreen -> no overlap/silk DRC
  user_sim.py          simulated users build 3 boards end to end (555 blinker THT, USB-C 3V3 regulator,
                       4-layer BME280 I2C sensor) and log every failing step
  hierarchy_test.py    root + power sheet + one sheet used twice: refs, cross-sheet nets, ERC 0, sync
  sch_parts_test.py    custom SOIC/header/QFN footprints + symbol, lint finds planted faults, annotate, title
                       block, ERC reads the project library, sync places the custom footprint with nets
  sch_move_test.py     moving / rotating symbols keeps the netlist identical (wires dragged), lint stays clean
  pcb_extra_test.py    keep-out, stitching (no vias in keep-outs, no dangling), queries, array, replace, stackup
  tools_never_crash_test.py  calls every tool with schema-shaped and hostile arguments (seeded); each must
                       answer or raise a clean error, leave the server alive, and write no stray files
  visual_check.py      Playwright before/after PNG of footprint moves (uses tests/_render.py)
```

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

49 tools, about 83,000 characters of names, texts and arguments, standing for some 350 functions. Most are families: one
keyword per kind, whose value is that kind's arguments, as in `add(track={'board_path': ..., 'points_mm': [[10, 10], [20, 10]],
'net': 'GND'})`. `tool_help('add.track')` gives a kind's whole text. Names from before the families (`add_track`, `list_nets`)
still answer, unlisted.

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
   `layers=4` gives ground and the busiest supply a layer each. `left` lists what still needs you, `try` what to change
   when connections stay open (a net class of thinner tracks, closer together, or four layers). What you have set or placed
   stays. `fab` takes another board fab, and every value it goes by can be changed in `options` (`decided` lists them).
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
5. `auto_place` (annealed by default; `constraints` for keep-outs, regions, together / apart / hot parts; footprint rule areas are respected) (then `place_near` for touch-ups, `layout_report` to check), `fit_board_outline`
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

# What each module does

[MAP.md](../MAP.md) shows how the folders use each other. A new module gets a line here.

```
server.py              entry point (stdio); keeps pcbnew's C++ prints off the MCP channel
install.py             installs what dependencies.json lists; any Python, nothing else (docs/setup.md)
kicad_mcp/
  installed.py         what install.py put on this computer, added to the environment first of all; the tools folder; what a message says when something is missing
  on_demand.py         a program that a call needs and isn't here: the user is asked once, install.py installs it, the call goes on; the tool `install`
  app.py               shared MCP instance, pcbnew helpers; hands on kicad/'s paths and kicad-cli runner
  _copper/             the router, grown out of copper-kicad-mcp's guided/v2: pcb/core/ is the algorithm on plain data (no KiCad, no
                       part kinds), pcb/v2/ its stages, pcb/guided/ the plan, pcb/boardfile.py reads and writes the board
  _mixelpixx/          mixelpixx's SVG importer, vendored unchanged (its parser feeds import_svg_logo)
  answer.py            what a tool answers, cut to size with the rest kept for read_answer
  compact.py           the short forms of an answer's rows and texts
  families.py          tool families (add, set, list, get, delete, check, export, ...) and their instructions
  several.py           one call of a family with several things in it: in turn, and all or nothing where files change
  recipes.py           MCP prompts: the tool chains for common edits, with the checks between them
  kicad/               KiCad itself: where it is, running kicad-cli, reading and splicing its files
    cli.py               the one way kicad-cli is run, and a Python worker that uses pcbnew is started; a DRC or ERC is asked once for
                         each state of the design's files
    workers.py           jobs side by side, each in a Python process of its own: a search's candidates, a schematic's sheets
    lib_config.py        a settings folder with only the libraries a design uses, and in each only the parts it uses, so that DRC
                         and ERC start faster; the state of the files that they read
    paths.py             where KiCad, its libraries and its settings are; library tables (stdlib only)
    _fill_worker.py      fills a board's zones, as a child process
    _stale_worker.py     finds the zones whose fill is out of date, as a child process
    sexpr.py             small s-expression reader/splicer
    given.py             what a caller gave, checked: numbers and texts, with the errors that name them (stdlib only)
    older.py             files that KiCad 5, 6 and 7 wrote, given as KiCad 10 would write them; the first edit brings the whole project forward
    own_names.py         a sheet's parts under the reference and unit they have in this design, where its text says another design's
    files.py             writes a design file whole or not at all; holds a tool's many writes back until it has ended
  bake/                a circuit's or some gates' behaviour as a small model that runs fast (docs/live-cosim.md); knows nothing of a design
    equations.py         SPICE lines -> equations -> the arrays data/bake/BakedCircuit.cs runs; what it has no equation for is named
    bake.py              one block, then cuts and coarser times, each tried by running it and kept only if faster and close enough
    logic.py             gates -> the smallest state machine that behaves the same, with its delays, glitches and power-up states;
                         no board uses it yet
    known.py             optional shortcuts for bake.py: which cuts to try on a board
    to_js.py             BakedCircuit.cs as JavaScript, for avr8js and rp2040js
  calc/                engineering calculators
    copper_heat.py       how warm a net's tracks and vias get, each cooled by the copper it is joined to
    plane.py             points, segments and outlines in the plane
    line_field.py        a small field solution for pair and off-centre track impedances (calculators.py uses it)
    calculators.py       IPC-2221 trace width, trace resistance, via capacity, microstrip / stripline / differential
                         impedance and width for a target impedance (can read the board's stackup)
    calculators_more.py  the other calculator panels: regulator divider, attenuators, E-series, colour code,
                         IPC-2221 spacing, fusing current, cable size, wavelength, galvanic corrosion, board classes
    choices.py           what a tool decides by itself as a table of defaults, each changed by name
                         (finish_board options, route_board pour_vias)
    regulator_name.py    a fixed regulator's output voltage, from what its symbol says of it or from its part number
  sch/                 schematics
    sch_autoplace.py     auto_layout_schematic: places every part, then draws power, wires and labels
    sch_compose.py       how auto-layout draws: each many-pinned part with all that hangs on its pins as one block, every
                         box and wire a set gap from the rest, blocks packed by wire length and flow, near names made wires
    symbol_stretch.py    a longer copy of a symbol, with more room between its pins and nothing else changed, kept in
                         the project's own library
    text_size.py         how much room text takes, letter by letter, and where labels, names and pin numbers lie
    sch_scene.py         everything drawn on a sheet with its box, for the drawing check
    nets_kept.py         reads a new drawing's nets back (KiCad's netlist) before it is written, and tells what an edit did to them
    project_nets.py      a whole project's nets by KiCad's reading; a guard for tools that only change how a sheet looks
    sch_move.py          move_schematic_symbol: what hangs on a part's pins goes with it, or nothing is written
    sch_power.py         connect_power, wire_power, decouple: power wiring that reads like a hand-drawn sheet
    style.py             the project's drawing choices (kicad_mcp_style.json), which every drawing tool follows
    sch_drawing_check.py drawing rules for check_board: wires through parts, diagonal wires, overlapping parts,
                         sideways power symbols, off-grid pins, overlapping text (a warning), caps joined only by name or parked
                         further than decap_max from the pins they serve (38.1 mm: it catches a cap parked across
                         the sheet, not one a row or two away; `params.decap_max_mm` tightens it), parts with
                         nothing wired to another part, a power symbol or a global label
    sch_router.py        route_schematic_nets: real schematic wires for whole nets. A* over (grid cell, direction) with
                         costs for length, bends, crossings and hugging parts; multi-pin nets grow as a Prim tree with
                         junctions; short nets first, failed nets first in a new round (rip-up); other nets
                         crossed only at right angles, or not at all for auto-layout; label fallback when
                         boxed in. connect_pins uses it.
    schematic.py         add_symbol, pins, wires, labels, label_pin, power, PWR_FLAG, no-connect,
                         junctions, fields, move/delete
    schematic_extra.py   lint_schematic (dangling wires, floating / single-use labels, sheet pin vs label, missing
                         footprints, duplicate / unannotated refs, off-grid), annotate_schematic, add_schematic_text,
                         set_title_block, set_paper
    sch_units_buses.py   multi-unit parts (add_symbol_units, list_symbol_units, unit pins), buses, bus entries,
                         bus labels (D[0..7], {SDA SCL}), add_bus_fanout
    sch_graphics_variants.py  schematic rectangles / circles / arcs / polylines, assembly variants (KiCad 10 native,
                         per-variant DNP and field overrides, variant BOM), pin types, update symbols from library,
                         bulk field edits
    netlist.py           the netlist as kicad-cli exports it, read in one place: as KiCad lists it, or by part and net
                         (kept until a sheet changes) for the checks and the simulation
    sheets.py            which sheets a project has: its root, the tree of sheet files, the references on them; reading only
    hierarchy.py         add_sheet, add_sheet_pin, list_sheets, remove_sheet; per-instance references for reused sheets
    sch_project_more.py  library tables (list / create / register / remove / re-point), library symbols and
                         footprints (list, inspect, copy, rename, delete, fields, validate, duplicates);
                         schematic queries and edits (one symbol in full, flags, fields,
                         delete / move wires and labels, connectivity at a point, region, layout check, grid snap,
                         replace_symbol, rename_net, unconnected pins, sheet properties, net-class directives,
                         back-annotation from the board)
    sch_nets.py          name_net / name_nets (name a wired net), reconnect_pin (move a pin onto another net),
                         each checked against kicad-cli's netlist and undone when wrong
    sch_tidy.py          tidy_schematic, arrange_symbols, untangle_labels
    symbol_read.py       one placed symbol and its drawing as plain values: pins, place, fields
    sheet_nets.py        the nets of one sheet as drawn, read without kicad-cli; what an edit compares before and after
  pcb/                 boards
    courtyard.py         footprint courtyards, for the overlap checks and the placement
    track_ends.py        route_board: ends that only brush a pad, via or track are carried on into it, tails and scraps that
                         join nothing are cleared away
    board.py             footprints: place / move / rotate / flip / lock / align / distribute / grid,
                         outline (rounded), text, mounting holes, footprint search
    rules.py             net classes (widths, clearances, vias), design rules + fab presets, custom .kicad_dru rules
    routing.py           nets, tracks, route_pads, vias, zones, fill_zones (in a child process), layer count;
                         track and via sizes default to the net class
    specctra.py          export_dsn, import_ses: hand a board to an external autorouter and read its session back
    guided_route.py      route_board, route_analyze: built-in autorouter; removes dangling stubs afterwards
    route_conditions.py  route_board: the conditions a board is routed under, quantities with a lower and an upper bound as data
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
    edge_check.py        check_edge_connectors: each USB, barrel, RJ45, audio or edge coax socket's mouth on the
                         board edge (the footprint's "PCB Edge" marker, else the body side away from its pads)
    layout.py            auto_place, place_near, fit_board_outline, tidy_silkscreen, layout_report
    placer.py            connectivity-driven placement engine (from copper-kicad-mcp)
    place_anneal.py      auto_place's optimiser: settled starts, then seeded simulated annealing (moves, swaps,
                         rotations) on ratsnest + soft penalties (together / apart / hot); hard keep-outs (also
                         the board's footprint rule areas) and per-part regions are never violated
    fabs.py              the board fabs as data (data/fabs.json): limits, preset, order formats; a project's own
                         boardman_fabs.json beside the board adds one or changes one name by name
    part.py              a footprint as the placer sees it, and what is read off names and values (ground, farads)
    part_gaps.py         how far apart two parts stand, and an assembler's table of least gaps (data/part_gaps.json)
    place_rules.py       every number auto_place goes by, as data: default, range, meaning
    bounds.py            the formulas its distances come from: copper, volts, bending, heat, coils, loop inductance, a crystal's
                         load, voltage drop, sensitive pins, protection
    place_limits.py      its limits, one small unit each: what stays together (upper) and what stays apart (lower)
    spacing.py           the room between parts: each pair's least gap, and how spare room is shared out, between groups first
    settle.py            its start: all parts at once, pushed apart and pulled by their nets until they come to rest
    legalize.py          from where they came to rest to legal places: the largest first, the nearest free place
    via_room.py          the via places under ball-grid chips, and which pads are left without one
    trouble.py           what is wrong with a board as it stands: what is open or missed, what is in the way, how much room is missing
    arrange_board.py     arrange_board: a board placed by the small core to a list of conditions; layout_conditions: that list
    layout_seeds.py      one layout problem from several seeds side by side, and the best answer
    arrange_route.py     arrange_and_route: the loop round it and the router: make room where the router got stuck, then the next seed
    conditions.py        the list itself: quantities, bounds, reading and checking, ranges that only narrow
    board_conditions.py  a board as that list and as bodies: which capacitor serves which pin, what belongs where, by the formulas in bounds.py
    arrange/             the core, which knows nothing of circuits: rest.py (push and pull), setdown.py (the largest first), redo.py (lift a few
                         and set them down better, over and over), grow.py (more room round what many wires cross),
                         nudge.py (the last mm of a missed limit, on a finer grid), layout.py (what a layout costs, a body's best free place), data.py (what goes in and out)
    pairs.py             which nets are the two lines of a pair, and the parts that stand in both alike
    place_route.py       place_and_route: place, route, make room where the router got stuck, place again
    choices.py           the big choices in words (the edge a plug goes to, the pin a part is for), turned into what the search keeps
    arrange_choices.py   the big choices as entries of that list, a board placed by them, and which of its conditions any layout misses
    place_board.py       what a caller sees of it: placement_guide, place_board, placement_trouble
    judgement.py         what the placer finds weak in a layout: parts short of room, lines that cross, chips apart
    cut_off.py           which pads of a poured net are cut off from the rest of it, and where
    outlines.py          the edges of polygons as arrays, and whether two polygons touch
    picture.py           a flat picture of a layout to look at (render_board)
    placement_guide.py   the placement rules in words, for whoever steers auto_place
    decaps.py            a chip's decoupling capacitors as one block, laid out exactly: which serves which pin, where
    track_room.py        whether the tracks a placement asks for find room, tile by tile, before any is drawn
    kept.py              which limits a layout misses, what that means, and what would help
    pour_vias.py         route_board: a via of its own for each surface-mount ground pad, down to its pour
    edge_silk.py         tidy_silkscreen: a part's silk lines that run past the board edge, cut there
    board_repair.py      repair_routing: after an edit, take up the copper DRC finds colliding and route it again
    live.py              the live tool: drive a running PCB editor over KiCad's IPC API
    live_edit.py         its items, add, remove and show: copper and text on the open board
    pcb_more.py          get_ratsnest, check_courtyard_overlaps, copy_routing_pattern, edit_pad, edit_library_pad (by
                         .kicad_mod path or project 'Lib:Name'),
                         set_items_locked, edit_zone, layer rules, DRC exclusions, net colours, measure_clearance,
                         find_track_crossings, footprint fields / attributes, layer config, board origins, ...
    diff_pairs.py        define_diff_pair (net class with pair width / gap + .kicad_dru rule: gap window, width,
                         skew, uncoupled length), list_diff_pairs, check_diff_pairs (measured skew, edge gap,
                         coupling and width against the rule)
  lib/                 symbol and footprint libraries, parts, plugins
    _libedit.py          editing a library file in place: only what changes is rewritten
    image_convert.py     Image converter: image_to_footprint, image_to_symbol (bitmap -> polygons with holes)
    symbol_editor.py     Symbol editor in place: pins, graphics, units / De Morgan, options, derived symbols
    footprint_editor.py  Footprint editor in place: pads and pad arrays, graphics, courtyard regeneration,
                         attributes, 3D models
    pcm.py               Plugin and Content Manager: list installed, install from .zip, uninstall, repositories,
                         search (network only with allow_network=True)
    custom_parts.py      create_symbol (box symbol from a pin list), create_footprint (pads, or row / dual / quad
                         patterns with optional thermal pad); written to project libraries and registered
  checks/              is the design right: ERC / DRC, voltages, stress, signals, copper
    part_facts.py        amps, volts and watts of a board's parts, from its schematic and intent, for bounds.py
    dc_currents.py       each part's DC current from a solved ngspice operating point, and whether that point holds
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
                         series fuses / beads / FETs / diodes) with the intent's loads, diodes the wrong way round, then every power-path part
                         against its derated rating (current, dropout, junction temperature, inductor peak / RMS,
                         ripple current, FET Vgs / Vds, TVS standoff), caps and resistors by ngspice at the rail
                         corners (a part on a net ngspice can't solve is named as unchecked); unknown power-path
                         ratings fail unless waived; a nominal power budget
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
    cli_tools.py         run_drc, run_erc
    verdict.py           how a check ends: passed, failed, or not checked with the reason (never a silent pass)
    power_widths.py      route_board: track widths from the currents the intent states, thin stretches widened, and what
                         stands beside them
                         where there is room
    spice_study.py, spice_measure.py  simulate's figures, varied values, tolerances, tf / sens / pz
  datasheets/          register tables from datasheets, and the Renode models made from them
    datasheet_tools.py   read_datasheet_tables and check_register_table, the two tools around the calling model
    pdf_tables.py        a PDF's tables with their pages and captions
    register_draft.py    a first register table from those
    register_check.py    a register table against a reference, its cited pages and its datasheet link
    renode_stub.py       register table (JSON from a datasheet) -> Renode model: C# I2C / SPI peripheral compiled by
                         Renode at load, or a Python MMIO block; standard library only (modelgen/gen/stub.py runs it)
  silicon/             chips of your own, in Verilog: described, compiled, tested, laid out
    own_chips.py         the tools for them: create(own_chip) makes one from what it must do and ready blocks, check(own_chip) compiles
                         it with Verilator, runs its tests and tests those with planted faults, and run_firmware / export_renode take it as `chips`:
                         a part on the board, on SPI and plain pins, in step with the firmware. Its stage 'layout'
                         makes gates and a layout of it with LibreLane, checks both, and tests the gates; its stage 'chip' makes the
                         whole chip as a maker takes it, with pads and the maker's own check, and its module for a board. Kit
                         (GF180MCU, SkyWater 130) and maker (wafer.space, Tiny Tapeout) are choices. Stage 'fpga' fits it to
                         an iCE40 or ECP5 FPGA and tests what was fitted, with firmware too (docs/own-chips.md)
    description.py       reads and checks a chip.json: the part, the top module, the clock and the pins
    build.py             the Verilog to a shared library, by Verilator; the same chip is compiled once
    sim.py               ChipSim, a chip driven pin by pin from Python: what a chip's test.py is written with
    blocks.py            the ready blocks (data/silicon/blocks) and the joining of them: registers over SPI, events, a C header
    check.py             runs a chip's own tests, each in a fresh chip, in a process of its own
    planted.py           plants small faults in a chip's Verilog to see which of them its tests notice
    same.py              proves with Yosys that the laid out gates equal the Verilog, clocks and resets included
    layout.py            the Verilog as gates of an open chip kit, placed, wired and checked by LibreLane
    makers.py            who makes the chip, and what each takes: wafer.space, Tiny Tapeout; adding one is adding an entry
    later.py             the check of a whole chip, which runs on by itself for up to hours, and where it stands
    renode.py            the chip as a part of a board's Renode simulation
    fpga.py              the Verilog fitted to an FPGA, with open source tools; fpga_families.py has the FPGAs
  sim/                 firmware running on the board as drawn
    backend.py           what the bench needs of a simulator: a Backend and its Snapshot
    backend_renode.py    Renode as that backend, through its monitor
    cosim.py             the whole board in step: the circuit in ngspice, the firmware in its simulator
    cosim_spice.py       ngspice stepped a slice at a time, for cosim
    cosim_live.py        LiveCosim: cosim with its circuit baked, compared with ngspice; cosim.py knows nothing of it
    cosim_live_chips.py  that circuit beside the chip, in Renode and in the JavaScript simulators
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
    cortex_fault.py      a Cortex-M's fault registers in words, for a run that ended in a fault
    fw_build.py          compiles a project's folder, whichever tool builds it, and reads errors, sizes and the ELF; fw_tools.py
                         finds the compilers; fw_run.py: run_firmware on a folder
    fw_pin_rules.py      check(firmware_pins)'s: a function the chip hasn't got on a pin, direction, pull and clock against the board
    renode_chip.py       the chip's Renode file, with boardman's own models where Renode's are wrong or missing (timers, DMA, I2C, clocks, flash,
                         ADC: data/renode/*.cs), as data/renode/chips/<cpu>.json describes them, each a named entry
    stm32_clocks.py      what clock an STM32's timers have, from the pin file's core clock and APB prescalers
    stm32_setup.py       after a run on an STM32: clock enables, pin modes, alternate functions and baud rates against the pin file
    usb_overlay.py       USB on the STM32F042 / F072 and Nordic's nRF52 in Renode: boardman's own model of the peripheral and of a host
                         (data/renode/*.cs), and what the host saw: descriptors, HID reports by field name, errors.
                         On Linux, `bench_open(usbip=3240)` offers the device to the PC itself instead:
                         `sudo usbip attach -r 127.0.0.1 -b 1-1`, and it is a gamepad or serial port there
                         (docs/usb-real-drivers.md: which systems' own drivers have taken it)
    chip_platforms.py    chips whose whole Renode platform is boardman's own, made by modelgen/nrf: Nordic's nRF52840, nRF52833
                         and nRF54L15 with their radios: the main chip in data/renode/chips/<chip>.repl and .json, each part beside it in
                         <chip>/, its model in a C# file of its own (data/renode/BoardmanNrf*.cs)
    chip_config.py       what such a chip is made of, as a config to read and change (data/renode/chips/configs/), and a project's
                         own config with its own blocks in C# (docs/chip-configs.md)
    peers.py             a second device on the same air: a simulated computer for a Bluetooth gamepad, keyboard or mouse
                         (data/peers/), or another chip with any program
    fwsim.py             firmware for chips Renode has no core for, in a simulator run as a separate Node.js process
                         (data/fwsim/, chip facts in data/chips/): ATmega328P and ATtiny85 on avr8js, RP2040 on
                         rp2040js, which `python -m kicad_mcp.fwsim` fetches once; avr_instructions.mjs puts right what avr8js gets wrong; bench_worker.py puts the board around it for
                         run_firmware, the bench and the co-simulation
    bench.py             the interactive test bench's board: the firmware running live in
                         Renode on the board as drawn; press buttons, move a stick or set an ADC voltage, hold a pin,
                         type into a UART, and watch pins, LEDs, PWM duty, a motor behind its transistor and serial
                         output; Renode's missing pull-ups put in by a read hook. docs/bench.md
    bench_tools.py       bench_open / bench / bench_close, and `python -m kicad_mcp.bench`
    bench_desk.py        one bench as its page sees it: the elements, the inputs given, what each address did, live or in the circuit
    bench_elements.py    the kinds of element (bench_ui/elements/, and the user's own beside the board) and their settings
    bench_layout.py      the arrangement: add, change, move, remove, undo; kept in bench.json beside the board
    bench_flow.py        places elements in rows without holes, on the wide page and on a phone's
    bench_suggest.py     the first arrangement, from what the board has and the firmware does
    bench_signals.py     the addresses an element can be joined to, their units and ranges, and the numbers in printed text
    bench_circuit.py     the co-simulation behind the page, in a thread of its own, compiled (cosim_live.py) or exact (cosim.py)
    bench_web.py         serves the page (127.0.0.1 only): bench_ui/ and the board drawn from the PCB
    demo.py              one HTML file of a board that anyone can open and work: each control's run recorded and played back. docs/bench.md
    inside/              the bench's inside view: what a press sets off in the circuit, the chip and the firmware. docs/bench.md
      events.py          one thing that happened, whoever tells it: when, where, what it changed, what it goes back to
      source.py          Source, what tells the events, and sources/: circuit.py (nets), outside.py (presses, lamps, reports, print),
                         probe.py (registers, memory, interrupts and pins, the same for every simulator), with renode.py for Renode and
                         worker.py for avr8js and rp2040js; the probes themselves are in data/inside/
      recorder.py        joins the sources and finds what each event goes back to; steps.py tells a story as someone reads it
      elf_code.py        an address of the firmware as a function, a source line or a variable, and the way back to its caller
      pane.py            Pane, one way to look at it, and panes/: schematic.py, chip.py, firmware.py; drawn by bench_ui/panes/*.js
      view.py            open while a page looks, and nothing at all when none does
    hid_report.py        HID report descriptor parser (fields, sizes, logical ranges) for fw_props
    cosim_tools.py       cosimulate: cosim.py's circuit and firmware together, kept open between calls
    renode_tools.py      the renode tool; renode_session.py owns its Renode, renode_debug.py looks and steps, renode_trace.py
                         records and sums up, gdb_stub.py answers the toolchain's gdb (127.0.0.1 only), elf_info.py reads the ELF
  generated_tests/     the tests the tools write for a design
    circuit_tests.py     export_board_checks: a small test file that runs check_board, for CI
    property_tests.py    property_tests: generated property tests in three layers, each row naming its template
                         and the mistake it catches; missing part data listed, never passed
    fw_props.py          logic layer (firmware C on this PC, mocked registers) and embedded layer (the ELF in
                         Renode, register snapshots): inputs from the schematic, rules from pins.json, the HID
                         descriptor, the intent's firmware section and `tw-rule:` lines in the source
    circuit_props.py     circuit layer in ngspice from part data (intent parts): USB 4.4-5.5 V and cable, hot-plug
                         peak, inrush charge, tolerances, the intent's temperature range, motor start / flyback,
                         ESD on the USB lines; a failing case is shrunk to the deviations that break it
    properties.py        the property templates (DiscordBot's, plus catches and shrink): used by the tests and
                         by the generated property layers
  output/              what leaves the project: exports, order package, prices
    gerber_view.py       Gerber viewer: gerber_info, render_gerbers, compare_gerbers_to_board (own RS-274X / Excellon parser)
    drawing_sheet.py     Drawing sheet editor: create / list / add / edit / remove items, setup, assign to a project
    fab.py               fab_package: DRC/ERC gate, old copper fills refused, Gerbers + drill zip, BOM and CPL with
                         LCSC numbers and JLCPCB rotation corrections (data/jlc_rotations.json from
                         copper-kicad-mcp), PLACEMENT.txt saying how each part was turned and what to check
    cost.py              record_price / lookup_price (a price file the agent keeps: KICAD_MCP_PRICES, default
                         ~/.kicad-mcp/prices.json; vendors.json suggests where to look), estimate_cost (a board's
                         BOM at a quantity, naming every part with no number, no or stale price, too little stock)
    part_ranking.py      cost(rank=...): partscore/ with prices from that record
    exports.py           export_ (any kicad-cli export), export_fabrication, export_board_plot, export_schematic,
                         export_netlist, export_bom, export_library_svg, upgrade_files, run_jobset, render_3d,
                         kicad_version
  design/              the project as a whole: create, batch edits, sync, checkpoints
    project.py           create_project, list_projects, open_in_kicad
    netlist_design.py    design_from_netlist: compact text / JSON netlist (aliases, ranges, @sheets, NC, intent) ->
                         validated hierarchical schematic + ERC + synced board; every error reported at once
    redraw.py            redraw_schematic: draws a project's sheets afresh by the drawing rules; every net stays as it was,
                         or nothing is changed
    batch.py             sch_apply / pcb_apply: many schematic or board edits in one call, all-or-nothing
    sync.py              sync_pcb_from_schematic (headless "Update PCB"), get_netlist
    checkpoints.py       checkpoint / list_checkpoints / restore_checkpoint (copies of every design file under
                         <project>/.checkpoints/; a restore is itself undoable), edit_check (ERC/DRC counts by type
                         now vs a checkpoint, what got worse, optional kicad-cli preview)
  explore/             many candidates tried and scored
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
    layout_checks.py     check_impedance (routed tracks and the planes along them against impedance targets),
                         check_part_heat (each part's dissipation and junction temperature, hot parts passed to the
                         search)
    stands.py            how a layout stands, asked of a board as it is (check_layout)
    told.py              what finish_board says of a board that isn't done: what failed, what stood in the way, what to change next
    finish.py            finish_board: a synced board to one that can be ordered, in one call (placements routed side by
                         side, the best kept)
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
  test_bom_lines.py    one part is one line of the order, and a thermistor of value 10k is no resistor
  test_move_symbol.py  a schematic part goes where it is told and its connections with it; no unit is placed twice
  test_planted_small.py  a sign, a limit or a net wrong in made footprints, copied parts, vias, tracks, pairs and figures: one test each
  test_sync_again.py   a changed schematic brought to a board whose parts are placed: flags, nets, footprints, places
  test_survives.py     every design file and the price record survive a kill, a full disk and two servers
  test_planted_circuit_faults.py  one mistake put into a sound circuit (a diode the wrong way round) fails the check it belongs to
  test_store_structures.py  library tables, schematic / board / library-symbol fields and net colours answer as a
                       dict and the router's shape index as a set, over random edits and reloads
  conftest.py          fixtures: work (scratch dir), project, board; autouse cwd isolation + "no files written
                       into the repo" check + fresh board cache
  ci_parts.py          CI's parallel parts: deals the test files out by their time (ci_times.json; a file not in it
                       still runs) and checks that the parts together ran every test once. `ci_parts.py plan
                       ubuntu-24.04 5` shows them, `times` renews the times from a run's records.
                       Weekly .github/workflows/new-cases.yml runs the random tests on cases of a new number, printed
                       first; repeat one with PROPERTY_SEED_OFFSET=<number> python -m pytest <test>, or by hand on GitHub
  run_tests.py         runs tests/test_*.py without pytest (fixtures by name, ResourceWarning = error, also
                       when raised in a destructor);
                       `run_tests.py custom_parts -k symbols` to narrow; `pytest tests` also works if installed
  test_explore_core.py, test_explore_pcb.py, test_explore_sch.py, test_layout_checks.py  every term counts
                       exactly its planted mistake and nothing else, fixed limits can't be switched off,
                       constraints layer in order, a term named both hard and soft is refused, and only a better
                       candidate with no hard limit worse than the design has now is written
  test_custom_parts.py generated footprints load, courtyard holds every pad, no pads overlap; generated
                       symbols keep pins on grid, apart and outside the body; hostile patterns refused cleanly; every
                       pattern pad by pad (number, place, size) against KiCad's own footprint and the numbering rule
  test_arrange_parts.py  parts moved, turned, lined up, spread and set in a grid stand where the arithmetic says
  test_board_shapes.py outlines close with the right area, cutouts are holes, DXF matches its geometry, SVG rings
                       keep holes, dimensions measure in mm, hostile input refused
  test_highspeed.py    routed USB pair coupled with small skew, bus length group within tolerance, DRC clean
  test_place_anneal.py annealed placement keeps every hard constraint (keep-outs, rule areas, regions, locked /
                       keep parts), never longer wiring than greedy, soft constraints pull their way, same seed
                       same board, routes DRC clean, hostile constraints refused, greedy mode unchanged
  test_bounds.py       the distance formulas against sums by hand, the heat against a finite-difference sheet
  test_place_stages.py  the capacitor block against every choice, settling, track room, each limit's unit on its own
  test_part_spacing.py  least gaps kept on the saved board (one side, both, the caller's own), spare room shared out with the
                       layout limits held, electrolytics off warm parts, a filter's capacitor not taken for a supply's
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
  test_bluetooth.py    Nordic's radio chips: a button through pin, radio and air to a simulated computer, lost packets, two chip
                       families in one session, the bench, the circuit, USB with its cable, some of the manual's rules, a planted fault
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
  test_nodex.py        examples/NodeX-F407 as saved: schematic, board and the copper of its order files hold the nets its script
                       asks for, pin by pin; the comparison finds a joined, a split and a moved net
  test_chip_blocks.py  a chip made of ready blocks; tests that notice little don't pass; gates with a fault are never called equal
  test_own_chips.py    a chip written in Verilog, on a board with real firmware: no pin change lost, SPI's four modes, faults told
  test_chip_makers.py  the whole chip for each maker: every pin works from pad to pad, the packaged chip on a board with firmware
  test_chip_layout.py  a chip laid out with LibreLane; metal too close, a missing wire and changed gates are found (CI job chip layout)
  test_fpga.py         a chip fitted to FPGAs of two families: it does what its Verilog does, alone and with firmware; what doesn't fit is told
  test_fwsim_avr.py    ATmega328P and ATtiny85: timers, ADC, sleep, watchdog and pins against the datasheet's formulas, an
                       Arduino sketch on its unmodified core, a board in run_firmware, on the bench and with ngspice
  test_fwsim_rp2040.py RP2040 programs built with the unmodified Pico SDK: clocks, PWM, ADC, PIO, UART, watchdog and
                       flash, the boot ROM's arithmetic bit for bit, a Pico board in run_firmware and with ngspice
  test_firmware_pin_rules.py each of 19 wrong pin setups fails by its own check, right ones spelled otherwise pass, what no data knows is named
  test_stm32_clocks.py an STM32's PWM and timer interrupts against (PSC+1)(ARR+1)/f, on six families, on the bench and in the co-simulation
  test_bme280.py       boardman's BME280 against Bosch's compensation, over its whole range
  test_stm32_setup.py  firmware that works in Renode only is told: a clock never on, a wrong pin mode or function, a fault, a stray interrupt
  test_bake.py         baked circuits against ngspice and formulas, baked logic (a JK flip-flop and counters from gates) against its gates
  test_cosim_live.py   a co-simulation with its circuit baked against the same one in ngspice
  test_example_play.py  the README's example prints what the README shows
  test_cosim_rc.py     time on both sides of the co-simulation: a known PWM into an RC filter against its exact solution
  test_bench.py        the gamepad's firmware on the bench sees presses, stick voltages and the stick's push (no
                       false press from a floating pin), drives its rumble motor at the firmware's 60% duty; its
                       page draws the board and only takes same-origin JSON
  test_bench_page.py   the bench's page: its elements and arrangement, a display compared with the firmware's memory, an encoder on
                       a chip of one's own, a character display, the circuit behind the same page
  test_demo.py         the one HTML file of a board: against a fresh run, its playback in Node, another board, and a visitor in Chrome
  test_inside.py       the inside view: a source and a pane made up by the test; a press followed to the USB report in Renode; a
                       board whose pins and names are drawn by lot with its circuit; an interrupt from a pin on three kinds of chip
  test_specctra.py     SES import keeps existing tracks and lock flags; placement block stripped (no part moves)
  test_on_demand.py    a yes, a no, a failure, no network, no administrator rights, two calls at once
  test_install.py      install.py on made-up lists (a wrong hash, a failure, a second run), and that dependencies.json is whole and nothing disagrees with it
  setup_check.py       after an installation: the server as a client starts it, and a small job for each group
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
  _demo_page.py        works such a file in Chrome and keeps pictures of it (.github/workflows/demo.yml)
  visual_check.py      Playwright before/after PNG of footprint moves (uses tests/_render.py)
```

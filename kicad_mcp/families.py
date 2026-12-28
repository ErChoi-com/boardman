"""Tool families: one tool per verb, one keyword per thing it acts on (see app.family).

A verb becomes a family when its tools do the same job on different things: list(nets={...}) instead
of list_nets(...). Kinds keep the member's own name minus the verb, and their exact arguments. Tools that belong to one
task (wiring, tidying, cost) are a family too. What stays on its own is the backbone of a design, from
design_from_netlist to fab_package, and what a client calls all the time.

This module is imported last, so that a tool of any module falls into its verb's family by its name. When one tool does
all that another does, the other is retired: it still answers, and the list no longer pays for it.
"""
from . import app as _app
from .app import _ALL, ARGUMENTS_NOW, FAMILIES, family, now_names, replaced


def _kinds(*prefixes: str, extra: dict | None = None, but: tuple = ()) -> dict:
    """Every tool named <prefix><kind> for the prefixes, keyed by kind, `but` those kinds; extra adds odd-named members."""
    out = {n[len(p):]: n for p in prefixes for n in sorted(_ALL) if n.startswith(p) and n[len(p):] not in but}
    out.update(extra or {})
    return out


def _family(name: str, doc: str, kinds: dict, retired: dict | None = None) -> None:
    family(name, " ".join(doc.split()) + f" Several at once: more kinds, or a list for one. Details: tool_help('{name}.<kind>').", kinds, retired)


_family("calc", """Engineering calculators; nothing is read or written. trace_width / trace_resistance / via:
    IPC-2152/2221 current and resistance. impedance / width_for_impedance: microstrip, stripline and their
    differential forms. e_series, color_code, attenuator, regulator: component values. electrical_spacing,
    board_class: IPC-2221 clearances and classes. fusing_current, cable, wavelength, galvanic: the rest.
    Example: calc(trace_width={'current_a': 2, 'temp_rise_c': 10}).""", _kinds("calc_"))
_family("list", """List what something holds, without changing it, filtered by the arguments. Board kinds (nets, tracks,
    zones, layers, footprints, items_in_region, graphics, teardrops, diff_pairs, net_classes,
    drc_exclusions, 3d_models) take board_path; tracks (vias too: kind "via") and footprints filter by net, layer, value, side or rectangle.
    Schematic kinds (schematic_symbols, schematic_items, schematic_graphics, sheets, buses, symbol_units,
    unconnected_pins, variants) take schematic_path; library kinds (symbol_libraries, footprint_libraries,
    library_symbols, library_footprints, library_table) a library or project. renode_models: the MCUs and
    I2C / SPI parts a Renode simulation of a board can hold; renode_platforms: the chips Renode knows. Example: list(nets={'board_path': 'b.kicad_pcb'}).""",
        _kinds("list_", but=("tracks", "footprints", "vias_by_type"), extra={
            "tracks": "query_tracks", "footprints": "find_footprints", "items_in_region": "items_in_region"}),
        retired={"vias_by_type": "list_vias_by_type"})
_family("get", """Read one thing in detail, or measure it. A board: board_info (summary, with its extents), design_rules, stackup, board_origins, net_colors, layout_constraints. Nets: net_info,
    net_lengths (skew of pairs), ratsnest, net_at_point, via_report. Parts: pads, footprint_properties. clearance:
    distance between two items. A schematic: schematic_symbol, symbol_pins, netlist, schematic_connections_at,
    schematic_style. A library: symbol_info, library_symbol, library_footprint ('Library:Name').
    gerber_info, datasheet_tables (register maps of a PDF), kicad_version.
    Example: get(pads={'board_path': ..., 'ref': 'U1'}).""",
        _kinds("get_", but=("stackup_layers", "unit_pins"), extra={
            **{n: n for n in ("board_info", "net_info", "footprint_properties", "via_report", "schematic_connections_at",
                              "gerber_info", "kicad_version", "net_lengths")},
            "clearance": "measure_clearance", "datasheet_tables": "read_datasheet_tables"}),
        retired={"stackup_layers": "get_stackup_layers", "unit_pins": "get_unit_pins", "board_extents": "board_extents",
                 "layout_report": "layout_report"})
_family("add", """Add an item. Schematic kinds (symbol, symbol_units, wire, label, junction, no_connect, power_flag, bus*,
    sheet, sheet_pin, schematic_text, schematic_graphic, netclass_directive) take schematic_path;
    board kinds (track, arc_track, via of any type, zone, keepout, text, textbox, table, graphic, dimension, board_cutout,
    mounting_holes, stitching_vias, copper_thieving, layer_rule, length_rule, reference_image) take
    board_path. Positions are x_mm/y_mm. To connect a pin by name rather than by coordinates, use the connect
    tool. Example: add(track={'board_path': ..., 'points_mm': [[10, 10], [20, 10]], 'width_mm': 0.25, 'net': 'GND'}).""",
        _kinds("add_", but=("via", "via_advanced", *(f"schematic_{k}" for k in ("arc", "circle", "rectangle", "polyline"))),
               extra={"via": "add_via_advanced"}),
        retired={"via_advanced": "add_via_advanced",
                 **{f"schematic_{k}": f"add_schematic_{k}" for k in ("arc", "circle", "rectangle", "polyline")}})
ARGUMENTS_NOW["add_via_advanced"] = {"size_mm": "diameter_mm"}
_family("set", """Change a setting or property. Footprint kinds (footprint_field also for Value and Reference,
    footprint_attributes, 3d_model) take board_path and ref; board setup
    kinds (board_shape, fit_board_outline, board_thickness, board_origin, copper_layers, layers, stackup,
    design_rules, layout_rules, custom_rules, net_class, diff_pair, net (put pads on one), net_color, teardrops,
    voltage_clearance_rules, items_locked (parts by refs too), drc_violations (exclude them)) take board_path;
    symbol and sheet kinds (symbol_field, fields_bulk, field_position, symbol_flags, symbol_pin_type,
    sheet_property, schematic_style, title_block, paper, drawing_sheet, variant_symbol) take schematic_path.
    Example: set(footprint_field={'board_path': ..., 'ref': 'R1', 'field': 'Value', 'value': '10k'}).""",
        _kinds("set_", but=("footprint_value", "footprint_side", "footprint_locked", "variant_dnp", "board_outline"), extra={
            "fit_board_outline": "fit_board_outline", "layers": "configure_layers", "layout_rules": "layout_rules",
            "diff_pair": "define_diff_pair", "net": "assign_net", "drc_violations": "exclude_drc_violations",
            "drawing_sheet": "assign_drawing_sheet"}),
        retired={k: f"set_{k}" for k in ("footprint_value", "footprint_side", "footprint_locked", "variant_dnp", "board_outline")})
_family("delete", """Delete or remove items; the file is saved, so take a checkpoint first if unsure. Board kinds
    (footprint, items (anything, by uuid), tracks, track_at, zones, graphics, net_class, drc_exclusions, 3d_model)
    take board_path; schematic kinds (symbol, wire, junction, no_connect, label, sheet, schematic_graphics, symbol_field,
    variant) take schematic_path; library kinds (library_symbol, library_footprint, library_table_entry) a library.
    Example: delete(footprint={'board_path': ..., 'ref': 'R7'}).""",
        _kinds("delete_", "remove_", but=("graphic",)), retired={"graphic": "delete_graphic"})
_family("edit", """Change existing items in place, keeping their identity: pad, tracks (by uuid, or every one of a net or layer),
    round_track_corners, zone, text and graphic on a board (board_path; graphics and text by uuid),
    replace_footprint (swap a part's footprint), group_footprints, library_pad in a footprint library,
    drawing_sheet_item in a drawing sheet. Example: edit(pad={'board_path': ..., 'pads': ['U1.1'], 'size_mm': [1, 1.5]}).""",
        {**{k: v for k, v in _kinds("edit_").items() if k != "check"},
         **{n: n for n in ("round_track_corners", "replace_footprint", "group_footprints")}},
        retired={"modify_tracks": "modify_tracks"})
_family("check", """Check a design and report problems without changing it (run_drc and run_erc are KiCad's own checks).
    board: everything below that applies, in one verdict. layout: how a board's layout stands, what is open or missed, what stood
    in the way and what to change, as finish_board says it. The board: copper, stress, signals, courtyard_overlaps, diff_pairs,
    impedance, part_heat, edge_connectors, 3d_models, track_crossings, via_nets (against a good copy), gerbers (against
    their board). The circuit: design, voltages, analog, worst_case; the drawing: schematic_layout, lint. property_tests:
    generated tests of firmware and circuit. own_chip: a chip of your own in Verilog, compiled and tested, and with stage
    'layout' laid out or 'fpga' fitted to an FPGA, and checked. firmware_pins: the firmware's pin setup against the schematic.
    register_table, symbol_library, duplicate_symbols: library data. edit: re-run ERC or DRC and compare with a
    checkpoint, to see what an edit broke. Example: check(board={'path': 'b.kicad_pcb'}).""",
        _kinds("check_", extra={
            "edit": "edit_check", "worst_case": "worst_case", "lint": "lint_schematic", "via_nets": "audit_via_nets",
            "symbol_library": "validate_symbol_library", "gerbers": "compare_gerbers_to_board",
            "track_crossings": "find_track_crossings", "duplicate_symbols": "find_duplicate_symbols",
            "property_tests": "property_tests"}))
_family("export", """Write files from a design: fabrication (gerbers, drill, positions), board_plot (PDF/SVG),
    3d (STEP/VRML), dsn (for an external router), bom and variant_bom, netlist, schematic (PDF/SVG),
    library_svg, board_checks, renode (a Renode simulation of the board; run_firmware runs it), and jobset (several
    exports in one run). Example: export(bom={'schematic_path': ..., 'output': 'bom.csv'}).""",
        _kinds("export_", extra={"jobset": "run_jobset"}))
_family("create", """Create something new: project, symbol / footprint / library, 3d_model (a box for a part without one),
    variant (an assembly variant of a schematic), drawing_sheet, firmware (a C project for the board's microcontroller, its pins set
    up from the schematic; run_firmware compiles and runs it),
    own_chip (a chip of your own in Verilog, from an example).
    Example: create(project={'directory': 'boards', 'name': 'blinky'}).""", _kinds("create_"))
_family("move", """Move things that exist: footprint (where a part stands: its place, angle and side), and several parts in
    order: align, distribute, grid; footprint_text; schematic_symbol and label (schematic_path). Locked
    footprints refuse to move. Many parts: move(footprint=[{...}, {...}]). Example: move(footprint={'board_path': ..., 'ref': 'U1', 'x_mm': 20, 'y_mm': 15}).""",
        _kinds("move_", but=("footprints",), extra={"align": "align_footprints",
                               "distribute": "distribute_footprints", "grid": "arrange_grid"}),
        retired={"footprints": "move_footprints", "rotate": "rotate_footprint"})
_family("place", """Put footprints on a board: board (all of its parts, or some, by the layout rules; finish_board does this in several ways,
    routes each and keeps the best), footprint (one from a library), footprint_array (a grid of copies),
    near (beside another part, e.g. a decoupling cap by its IC), duplicate (a copy of a placed one).
    Example: place(near={'board_path': ..., 'ref': 'C1', 'anchor': 'U1'}).""",
        _kinds("place_", but=("and_route",), extra={"duplicate": "duplicate_footprint"}), retired={"and_route": "place_and_route", "arrange": "arrange_board",       # until the new placer takes over place(board=...)
                                                                                              "conditions": "layout_conditions"})
_family("import", """Bring outside data in: dxf_outline (board outline from DXF), svg_logo (silkscreen
    art), image_to_footprint and image_to_symbol (a bitmap as artwork), ses (an autorouter's session), board (another EDA
    tool's board), from_pcb (footprints changed on the board, back into the schematic). Example:
    import(dxf_outline={'board_path': ..., 'dxf_path': 'outline.dxf'}).""",
        _kinds("import_", extra={"image_to_footprint": "image_to_footprint", "image_to_symbol": "image_to_symbol",
                                 "from_pcb": "backannotate_from_pcb"}))
_family("search", """Search the installed libraries by keyword: symbols, footprints. Example:
    search(symbols={'query': 'LM358'}).""", _kinds("search_"))
_family("copy", """Copy library_symbol / library_footprint into a project library, or a routing_pattern from one
    group of parts to identical groups. Example: copy(library_symbol={'lib_id': 'Device:R', 'project': ...,
    'dest_library': 'local'}).""", _kinds("copy_"))
_family("connect", """Connect pins on a schematic. label: a pin to a named net, the simplest way; pins: a wire between two;
    nets: real wires for whole nets, routed around the parts; power: one pin to a rail, wire_power: many; decouple: a
    capacitor beside a supply pin. Change a connection: reconnect (a pin onto another net), name (a wired net),
    rename. Example: connect(label={'schematic_path': ..., 'pin': 'U1.3', 'net': 'SDA'}).""",
        {"label": "label_pin", "pins": "connect_pins", "nets": "route_schematic_nets", "power": "connect_power",
         "wire_power": "wire_power", "decouple": "decouple", "reconnect": "reconnect_pin", "name": "name_net",
         "rename": "rename_net"}, retired={"label_unit_pin": "label_unit_pin"})
_family("tidy", """Make a drawing readable; no connection changes. A schematic: schematic (lay the sheet out again),
    labels (texts off parts and wires), fields (Reference and Value beside the body), symbols (a row, column or grid
    of parts), grid (everything back on it), annotate (number the references). A board: silkscreen (reference texts to
    free spots). Example: tidy(schematic={'schematic_path': ...}).""",
        {"schematic": "tidy_schematic", "labels": "untangle_labels", "fields": "autoplace_fields",
         "symbols": "arrange_symbols", "grid": "snap_schematic_to_grid", "annotate": "annotate_schematic",
         "silkscreen": "tidy_silkscreen"})
_family("route", """Route a board's copper. board: autoroute every open connection with the built-in router, the parts staying where they are; analyze: what is
    hard to route and a plan to edit, nothing changed; pads: one simple track between two pads; repair: after an edit,
    take up the tracks in DRC errors and route them again; teardrops: build them. Pour planes first, then route.
    Example: route(board={'board_path': ...}).""",
        {"board": "route_board", "analyze": "route_analyze", "pads": "route_pads", "repair": "repair_routing",
         "teardrops": "generate_teardrops"})
_family("explore", """Make many candidates, score each against the constraints and keep the best: layouts (placement and routing
    of a board), schematic (a sheet's drawing). Nothing is written unless apply is true.
    Example: explore(layouts={'board_path': ..., 'candidates': 4}).""",
        {"layouts": "explore_layouts", "schematic": "explore_schematic"})
_family("render", """Pictures: board (its copper, pads and labels on each side, to look at a layout), 3d (raytraced; show=true returns it
    to look at), gerbers (a fab's files). Example: render(board={'board_path': ...}).""",
        {"board": "render_board", "3d": "render_3d", "gerbers": "render_gerbers"})
_family("library", """Work on symbol and footprint libraries and the parts that use them: register (an existing library in a
    project), rename (a symbol, in the library and on the sheets), replace (the library part behind placed symbols),
    update (placed symbols from their library), upgrade_files (to KiCad 10's format). To make parts use create, sym
    and fp. Example: library(update={'schematic_path': ...}).""",
        {"register": "register_library", "rename": "rename_library_symbol", "replace": "replace_symbol",
         "update": "update_symbol_from_library", "upgrade_files": "upgrade_files"})
_family("cost", """What a board costs, from a record of prices that you looked up: estimate (a board's bill of materials at a
    quantity), lookup (one part), record (store a price with its source). rank picks the part to buy from several
    candidates, by their datasheet figures at worst case and that price (rank={'type': 'inductor'} says what it needs).
    Example: cost(estimate={'board_path': ..., 'quantity': 10}).""",
        {"estimate": "estimate_cost", "lookup": "lookup_price", "record": "record_price", "rank": "rank_parts"})
_family("live", """Act on the board open in a running KiCad PCB editor (no file edits; changes show at once):
    open_in_kicad opens a file there; status, list_footprints, select / selection, move_footprints, flip_footprint,
    refill_zones; items (its tracks, vias, zones, text, nets), add (tracks, vias, zones, text) and remove, each one undo
    step; show (visible layers); then save or revert. Example: live(move_footprints={'moves': [{'ref': 'U1', 'x_mm': 20, 'y_mm': 15}]}).""",
        _kinds("live_", but=("move_footprint",), extra={"open_in_kicad": "open_in_kicad"}),
        retired={"move_footprint": "live_move_footprint"})
_family("renode", """Debug firmware in Renode as with a probe. open: an ELF on a chip (a name from list(renode_platforms={}),
    or a .kicad_sch), or several chips joined by links. Time stands still between calls: run and step move it and say
    where the processor stopped and why. breakpoints: on code, on a variable or register being written, on an interrupt.
    To look: registers, memory, peripheral (registers by name), stack (the backtrace), symbols, state; these take a
    bench's id too. trace: where the time goes, or every access to a peripheral. input: serial text, pins, a sensor's
    values. snapshot, log, close. To press buttons on a board while its firmware runs, use bench_open; for one run from
    start to end, run_firmware. Example: renode(open={'elf': 'fw.elf', 'platform': 'stm32f072'}).""", _kinds("renode_"))
_family("sym", """Edit a symbol in a symbol library; every kind takes library and (but for derive) symbol.
    Pins: add_pin, edit_pin, delete_pin, renumber_pins. Body: add_graphic, edit_graphic, delete_graphic.
    Whole symbol: set_options, set_units, derive (a new symbol based on an existing one). Example:
    sym(add_pin={'library': ..., 'symbol': 'MyIC', 'number': '1', 'name': 'VCC'}).""", _kinds("sym_"))
_family("fp", """Edit a footprint in a footprint library; every kind takes footprint ('Library:Name').
    add_pad / delete_pad, add_graphic / delete_graphic, set_properties, regenerate_courtyard (after pads
    change). Example: fp(add_pad={'footprint': 'MyLib:SOT23', 'number': '1'}).""", _kinds("fp_"))
_family("pcm", """KiCad's Plugin and Content Manager: repositories, search, install_from_zip, list_installed,
    uninstall. Example: pcm(search={'query': 'teardrops'}).""", _kinds("pcm_"))
_family("find", "Now list(footprints=...), check(track_crossings=...) and check(duplicate_symbols=...).", {}, _kinds("find_"))

for _name, _now in {
        "drc_violations": "run_drc(severity=...)", "footprint_info": "get(library_footprint=...)",
        "list_tracks": "list(tracks=...)", "list_footprints": "list(footprints=...)", "add_via": "add(via=...)",
        "schematic_items_in_region": "list(schematic_items={'region_mm': [...]})", "tool_groups": "tool_help()",
        "bench_close": "bench(close=True)", "set_board_outline": "set(board_shape=...)",
        "set_footprint_value": "set(footprint_field=...)", "set_variant_dnp": "set(variant_symbol=...)",
        "delete_graphic": "delete(items=...)", "get_stackup_layers": "get(stackup=...)",
        "get_unit_pins": "get(symbol_pins=...)", "label_unit_pin": "connect(label=...)",
        "live_move_footprint": "live(move_footprints=...)",
        # one job each: how a layout stands, laying a whole board out, where a part stands, which tracks to change
        "auto_place": "place(board=...)", "place_and_route": "finish_board", "placement_trouble": "check(layout=...)",
        "layout_report": "check(layout=...)", "move_footprints": "move(footprint=[...])", "rotate_footprint": "move(footprint={'turn_deg': ...})",
        "set_footprint_side": "move(footprint={'side': ...})", "set_footprint_locked": "set(items_locked=...)",
        "modify_tracks": "edit(tracks=...)", "list_vias_by_type": "list(tracks={'kind': 'via'})", "board_extents": "get(board_info=...)",
        **{f"add_schematic_{k}": "add(schematic_graphic=...)" for k in ("arc", "circle", "rectangle", "polyline")}}.items():
    replaced(_name, _now)



def _placed(r: dict) -> dict:
    """auto_place's answer for a client: whether it is done, what is missed and what would help, where the chips and plugs stand. The
    other moves, every limit's inputs and the rules used are 9,000 characters that nobody acts on."""
    rep = r["principles_report"]
    heads = {m["ref"] for m in r["moves"]} & {x.partition("\u2192")[0] for k in ("mcu", "ic", "regulator", "connector", "switch", "crystal") for x in r["roles"].get(k, ())}
    soft = {k: v for k, v in r["constraints_report"].items() if v and k not in ("hard_ok", "hot_spacing_mm")}
    out = {k: r[k] for k in ("ok", "applied", "unplaced", "loosened", "sides", "fit") if r.get(k) not in (None, [], {})}
    out |= {"placed": len(r["moves"]), "stands": {m["ref"]: [m["x"], m["y"], m["rot"], m["side"]] for m in r["moves"] if m["ref"] in heads},
            "wires_mm": {"before": r["ratsnest_before_mm"], "after": r["ratsnest_after_mm"]}}
    out |= {k: v for k, v in (("limits_missed", rep["limits_missed"]), ("would_help", rep.get("would_help")), ("constraints", soft),
                              ("over_full", [a for a in rep["track_room"].get("over_full") or () if a["full"] > 1]), ("overlaps_after", r["overlaps_after"]),
                              ("skipped", [x for x in r["skipped"] if x["ref"] not in r["unplaced"] and not x["skipped"].startswith(("locked", "board-only", "in keep"))])) if v}
    return out


def _pictured(r: dict) -> dict:
    """render_3d's answer: the picture is what was asked for. Which parts have no body on it is a line, not a row each with its paths."""
    bare = sorted({m["ref"] for m in r.get("missing_3d_models") or ()} | set(r.get("no_3d_model") or ()))
    return {**{k: r[k] for k in ("file", "width", "height")},
            **({"drawn_as_bare_pads": f"{len(bare)} parts whose 3D model isn't here: {', '.join(bare[:12])}{' ...' if len(bare) > 12 else ''}"} if bare else {})}


_app.BRIEF["render_3d"] = _pictured
_app.BRIEF["auto_place"] = _app.BRIEF["place_board"] = _placed

# what a tool says of other tools uses the names it is listed under
for _name, (_fn, *_rest) in _ALL.items():
    if _fn.__doc__ and _name not in FAMILIES:
        _fn.__doc__ = now_names(_fn.__doc__)

# What the names of a kind's arguments leave open, found by giving the bare list to a fresh model and reading what it guessed.
_SHAPES = "shape: rect (x, y a corner), circle (x, y the centre), obround, polygon"
_app.HINTS.update({
    "add.zone": "One layer a zone",
    "move.footprint": "side: top, bottom",
    "add.via": "via_type: through, blind, buried, micro",
    "get.net_info": "With the net's pads",
    "add.board_cutout": _SHAPES,
    "set.board_shape": _SHAPES,
    "export.fabrication": "format: gerbers, drill, pos, ipc2581, odb, ipcd356, gencad, stats; options: that kicad-cli export's own, as {'no_x2': true}",
    "export.3d": "format: step, glb, stl, ply, brep, xao, stpz, u3d, 3dpdf, vrml",
    "export.board_plot": "format: pdf, svg, dxf, ps; mode: single, separate, multipage",
    "renode.run": "until: a breakpoint's text, 'uart:ready' or 'uart:usart1:ready' for printed text",
    "renode.breakpoints": "add: 'main', 'main+0x12', 'write:counter', 'read:usart1.BaudRate', 'irq:SysTick'",
    "renode.step": "by: instruction, line, over, out",
    "renode.trace": "what: profile, calls, instructions, peripherals (with only: ['i2c1'])",
    "renode.memory": "at: a variable or address; format: hex, words, text, code",
    "renode.input": "uart: {'usart1': 'text'}, pins: {'PA3': true}, set: {'i2c1.bme280': {'Temperature': 21.5}}, link: {'uart1': false}",
    "live.items": "kind: tracks, vias, zones, text, nets",
    "live.add": "tracks: {net, layer, width_mm, points}; vias: {net, x_mm, y_mm, size_mm, drill_mm}; zones: {net, layers, outline}; "
                "text: {text, layer, x_mm, y_mm}",
    "live.move_footprints": "moves: {ref, x_mm, y_mm, relative?, rotation_deg?}",
    "create.firmware": "pins, for what the schematic leaves open: {'PA3': 'GPIO_Output', 'PC10': 'UART4_TX', 'PB1': {function, pull, on}, 'PA8': 'none'}",
    "cost.rank": "type alone says what requirements hold",
})

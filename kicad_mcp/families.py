"""Tool families: one tool per verb, one keyword per thing it acts on (see app.family).

A verb becomes a family when its tools do the same job on different things: list(nets={...}) instead
of list_nets(...). Kinds keep the member's own name minus the verb, and their exact arguments. Verbs
whose tools do different jobs (route_*, run_*) and one-off tools stay as they are.

This module only says which tools a family takes; activate() calls collect() once every module has
registered its tools, so where a module stands in kicad_mcp/__init__.py's import doesn't matter."""
from .app import _ALL, family


_FAMILIES: list = []        # (name, instructions, function giving {kind: member}), in the order declared


def _kinds(*prefixes: str, extra: dict | None = None, but: tuple = ()):
    """A function giving every tool named <prefix><kind> for the prefixes, keyed by kind; extra adds
    odd-named members, `but` names tools that fit a prefix and belong elsewhere."""
    def kinds() -> dict:
        return {**{n[len(p):]: n for p in prefixes for n in sorted(_ALL) if n.startswith(p) and n not in but},
                **(extra or {})}
    return kinds


def _family(name: str, doc: str, kinds) -> None:
    _FAMILIES.append((name, " ".join(doc.split()) + f" Details of one kind: tool_help('{name}.<kind>').", kinds))


def collect() -> None:
    """Make the families out of the tools registered so far."""
    for name, doc, kinds in [(name, doc, kinds()) for name, doc, kinds in _FAMILIES]:
        family(name, doc, kinds)


_family("calc", """Engineering calculators; nothing is read or written. trace_width / trace_resistance / via:
    IPC-2152/2221 current and resistance. impedance / width_for_impedance: microstrip, stripline and their
    differential forms. e_series, color_code, attenuator, regulator: component values. electrical_spacing,
    board_class: IPC-2221 clearances and classes. fusing_current, cable, wavelength, galvanic: the rest.
    Example: calc(trace_width={'current_a': 2, 'temp_rise_c': 10}).""", _kinds("calc_"))
_family("list", """List what something holds, without changing it. Board kinds (nets, tracks, zones, layers,
    footprints, graphics, teardrops, diff_pairs, vias_by_type, drc_exclusions, 3d_models) take board_path;
    schematic kinds (schematic_symbols, schematic_items, schematic_graphics, sheets, buses, symbol_units,
    unconnected_pins, variants) take schematic_path; library kinds (symbol_libraries, footprint_libraries,
    library_symbols, library_footprints, library_table) take a library or project; renode_models: the MCUs and
    I2C / SPI parts a Renode simulation of a board can hold (or, given a part, whether it can). Example:
    list(nets={'board_path': 'b.kicad_pcb'}).""", _kinds("list_"))
_family("get", """Read the details of one thing. Board kinds (pads, net_at_point, ratsnest, design_rules,
    stackup, stackup_layers, layout_constraints, board_origins, net_colors) take board_path, pads also a footprint ref;
    schematic kinds (schematic_symbol, netlist, schematic_style, symbol_pins, unit_pins) take
    schematic_path and usually a ref; symbol_info, library_symbol and library_footprint read a library part
    by 'Library:Name'. Example: get(pads={'board_path': ..., 'ref': 'U1'}).""", _kinds("get_"))
_family("add", """Add an item. Schematic kinds (symbol, wire, label, junction, no_connect, power_flag, bus*,
    sheet, sheet_pin, schematic_text/arc/circle/rectangle/polyline, textbox, table) take schematic_path;
    board kinds (track, arc_track, via, via_advanced, zone, keepout, text, graphic, dimension, board_cutout,
    mounting_holes, stitching_vias, copper_thieving, layer_rule, length_rule, netclass_directive) take
    board_path. Positions are x_mm/y_mm. To connect a pin by name rather than by coordinates, use label_pin
    or connect_pins. Example: add(track={'board_path': ..., 'points_mm': [[10, 10], [20, 10]], 'width_mm': 0.25, 'net': 'GND'}).""",
        _kinds("add_"))
_family("set", """Change a setting or property. Footprint kinds (footprint_value, footprint_field,
    footprint_side, footprint_locked, footprint_attributes, 3d_model) take board_path and ref; board setup
    kinds (board_outline, board_shape, board_thickness, board_origin, copper_layers, stackup, design_rules,
    custom_rules, net_class, net_color, teardrops, voltage_clearance_rules, items_locked) take board_path;
    symbol and sheet kinds (symbol_field, fields_bulk, field_position, symbol_flags, symbol_pin_type,
    sheet_property, schematic_style, title_block, paper, variant_*) take schematic_path.
    Example: set(footprint_value={'board_path': ..., 'ref': 'R1', 'value': '10k'}).""", _kinds("set_"))
_family("delete", """Delete or remove items; the file is saved, so take a checkpoint first if unsure. Board kinds
    (footprint, tracks, track_at, zones, graphic, graphics, items, net_class, drc_exclusions, 3d_model)
    take board_path; schematic kinds (symbol, wire, junction, label, sheet, schematic_graphics, symbol_field, variant)
    take schematic_path; library kinds (library_symbol, library_footprint, library_table_entry) a library.
    Example: delete(footprint={'board_path': ..., 'ref': 'R7'}).""", _kinds("delete_", "remove_"))
_family("edit", """Change an existing item in place, keeping its identity: pad, tracks, zone, text and graphic on
    a board (board_path; graphics and text by uuid), library_pad in a footprint library, drawing_sheet_item
    in a drawing sheet. Example: edit(pad={'board_path': ..., 'pads': ['U1.1'], 'size_mm': [1, 1.5]}).""",
        _kinds("edit_", but=("edit_check",)))
_family("check", """Check a design and report problems without changing it. board / copper / courtyard_overlaps /
    diff_pairs / edge_connectors / impedance / part_heat / signals / stress: the board; design / voltages / analog / schematic_layout: the schematic and its
    circuit; firmware_pins: the firmware's pin setup against the schematic; register_table: a register
    table written from a datasheet (format, cited pages, link, against a reference); edit: re-run ERC or
    DRC and compare with a checkpoint, to see what an edit broke. Example: check(board={'path': 'b.kicad_pcb'}).""",
        _kinds("check_", extra={"edit": "edit_check"}))
_family("export", """Write files from a design: fabrication (gerbers, drill, positions), board_plot (PDF/SVG),
    3d (STEP/VRML), dsn (for an external router), bom and variant_bom, netlist, schematic (PDF/SVG),
    library_svg, board_checks, and renode (a Renode simulation of the board; run_firmware runs it).
    Example: export(bom={'schematic_path': ..., 'output': 'bom.csv'}).""", _kinds("export_"))
_family("create", """Create something new: project, symbol / footprint / library, variant (an assembly
    variant of a schematic), drawing_sheet. Example: create(project={'directory': 'boards', 'name': 'blinky'}).""",
        _kinds("create_"))
_family("move", """Move things that exist: footprint (board_path, ref, x_mm, y_mm), footprints (many at once),
    footprint_text, schematic_symbol and label (schematic_path). Locked footprints refuse to move.
    Example: move(footprint={'board_path': ..., 'ref': 'U1', 'x_mm': 20, 'y_mm': 15}).""", _kinds("move_"))
_family("place", """Put footprints on a board: footprint (one from a library), footprint_array (a grid of copies),
    near (beside another part, e.g. a decoupling cap by its IC). For a whole board use auto_place.
    Example: place(near={'board_path': ..., 'ref': 'C1', 'anchor': 'U1'}).""", _kinds("place_"))
_family("import", """Bring outside data into a board: dxf_outline (board outline from DXF), svg_logo (silkscreen
    art), ses (an autorouter's session), board (another EDA tool's board). Example:
    import(dxf_outline={'board_path': ..., 'dxf_path': 'outline.dxf'}).""", _kinds("import_"))
_family("find", """Find problems or parts: track_crossings (tracks crossing on one layer), duplicate_symbols
    (repeated parts across libraries), footprints (footprints matching a pattern). Example:
    find(track_crossings={'board_path': ...}).""", _kinds("find_"))
_family("search", """Search the installed libraries by keyword: symbols, footprints. Example:
    search(symbols={'query': 'LM358'}).""", _kinds("search_"))
_family("copy", """Copy library_symbol / library_footprint into a project library, or a routing_pattern from one
    group of parts to identical groups. Example: copy(library_symbol={'lib_id': 'Device:R', 'project': ...,
    'dest_library': 'local'}).""", _kinds("copy_"))
_family("live", """Act on the board open in a running KiCad PCB editor (no file edits; changes show at once):
    status, list_footprints, select / selection, move_footprint(s), flip_footprint, refill_zones, then save
    or revert. Example: live(move_footprint={'ref': 'U1', 'x_mm': 20, 'y_mm': 15}).""", _kinds("live_"))
_family("sym", """Edit a symbol in a symbol library; every kind takes library and (but for derive) symbol.
    Pins: add_pin, edit_pin, delete_pin, renumber_pins. Body: add_graphic, edit_graphic, delete_graphic.
    Whole symbol: set_options, set_units, derive (a new symbol based on an existing one). Example:
    sym(add_pin={'library': ..., 'symbol': 'MyIC', 'number': '1', 'name': 'VCC'}).""", _kinds("sym_"))
_family("fp", """Edit a footprint in a footprint library; every kind takes footprint ('Library:Name').
    add_pad / delete_pad, add_graphic / delete_graphic, set_properties, regenerate_courtyard (after pads
    change). Example: fp(add_pad={'footprint': 'MyLib:SOT23', 'number': '1'}).""", _kinds("fp_"))
_family("pcm", """KiCad's Plugin and Content Manager: repositories, search, install_from_zip, list_installed,
    uninstall. Example: pcm(search={'query': 'teardrops'}).""", _kinds("pcm_"))

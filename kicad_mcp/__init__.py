"""KiCad MCP server package. Importing it registers every tool on `kicad_mcp.app.mcp`."""
from .app import mcp
from . import project, board, rules, routing, specctra, layout, cli_tools, schematic, batch, sync, live, live_edit, guided_route, hierarchy, fab, pcb_extra, schematic_extra, custom_parts, highspeed, board_shapes, pcb_vias_arcs, sch_units_buses, sch_graphics_variants, pcb_models_stackup, simulate, check_voltages, design_check, stress, copper_check, signals, firmware, circuit_tests, calculators, panelize, sch_router, sch_power, sch_autoplace, exports, pcb_more, sch_project_more, sch_tidy, checkpoints, diff_pairs, style, netlist_design, gerber_view, image_convert, calculators_more, drawing_sheet, symbol_editor, footprint_editor, pcm, tool_profiles, explore_pcb, explore_sch, layout_checks, sch_nets, board_repair, edge_check, cost, part_ranking, recipes, analog_check, datasheet_tools, property_tests, bench, cosim_tools, renode_tools, finish, own_chips, fw_create  # noqa: F401
from . import families  # noqa: F401  (last: it sorts the tools the modules above registered)
from .app import activate

activate()

__all__ = ["mcp"]

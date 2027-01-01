"""KiCad MCP server package. Importing it registers every tool on `kicad_mcp.app.mcp`."""
import os

from . import installed  # noqa: F401  (first: the modules below read the environment)

# One thread for numpy's linear algebra. Its matrices here are small (a few hundred rows), and with a thread for each core they
# wait for one another: up to ten times as long where several candidates, or KiCad, run at the same time.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

from .app import mcp
from .design import project, batch, sync, checkpoints, netlist_design, redraw  # noqa: F401
from .pcb import board, rules, routing, specctra, layout, live, live_edit, guided_route, place_route, arrange_board, arrange_route, place_board, pcb_extra, highspeed, board_shapes, pcb_vias_arcs, pcb_models_stackup, panelize, pcb_more, diff_pairs, board_repair, edge_check, picture  # noqa: F401
from .checks import cli_tools, simulate, check_voltages, design_check, stress, copper_check, signals, analog_check, part_facts  # noqa: F401
from .sch import schematic, hierarchy, schematic_extra, sch_units_buses, sch_graphics_variants, sch_router, sch_power, sch_autoplace, sch_project_more, sch_tidy, sch_move, style, sch_nets  # noqa: F401
from .output import fab, exports, gerber_view, drawing_sheet, cost, part_ranking  # noqa: F401
from .lib import custom_parts, image_convert, symbol_editor, footprint_editor, pcm  # noqa: F401
from .sim import firmware, bench_tools, cosim_tools, renode_tools, fw_create  # noqa: F401
from .generated_tests import circuit_tests, property_tests  # noqa: F401
from .calc import calculators, calculators_more  # noqa: F401
from . import tool_profiles, recipes  # noqa: F401
from .explore import explore_pcb, explore_sch, layout_checks, finish, stands  # noqa: F401
from .datasheets import datasheet_tools  # noqa: F401
from .silicon import own_chips  # noqa: F401
from . import on_demand  # noqa: F401
from . import families  # noqa: F401  (last: it sorts the tools the modules above registered)
from .app import activate

activate()

__all__ = ["mcp"]

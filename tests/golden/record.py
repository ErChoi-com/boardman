"""Golden outputs of the read-only board tools, on copies of the repo's three boards.

    python tests/golden/record.py        re-record tests/golden/<board>.json (by hand only, on code
                                         whose outputs are known good)

tests/test_golden_reads.py runs the same tools and compares. Each tool gets only the board path
(every other argument at its default) and runs on a copy of the board's folder in a temp folder;
the temp folder is written as <TMP> in the outputs. A tool that raises is recorded as its error.

Left out: tools that write the board or other files next to it (add/set/delete/edit..., fill_zones,
generate_teardrops, auto_place with apply, exports, fab_package, render_3d), tools that need ngspice,
Renode, the network or the GUI, and the slow searches (explore_layouts, route_board). Every tool below
gives identical output on two runs once _stable() has sorted kicad-cli's DRC items, which come back in
a different order each run (drc_violations' "index" follows that order, so it is dropped)."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
BOARDS = {
    "testdata_gamepad": "tests/testdata/gamepad/board/gamepad.kicad_pcb",
    "gamepad_two_stick": "examples/gamepad-two-stick/board/gamepad.kicad_pcb",
    "nodex_f407": "examples/NodeX-F407/NodeX-F407/NodeX-F407.kicad_pcb",
}
TOOLS = sorted("""
board_extents board_info check_3d_models check_courtyard_overlaps check_diff_pairs check_edge_connectors
check_impedance drc_violations find_footprints find_track_crossings get_board_origins get_design_rules
get_net_colors get_ratsnest get_stackup get_stackup_layers layout_report layout_rules list_3d_models
list_diff_pairs list_drc_exclusions list_footprints list_graphics list_layers list_net_classes list_nets
list_teardrops list_tracks list_vias_by_type list_zones net_lengths query_tracks route_analyze run_drc
via_report
""".split())


def _clean(v, tmp: str):
    """JSON-able copy of a tool's output with the temp folder written as <TMP>."""
    if isinstance(v, dict):
        return {str(k): _clean(x, tmp) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x, tmp) for x in v]
    if isinstance(v, str):
        return v.replace(tmp, "<TMP>")
    if v is None or isinstance(v, (bool, int, float)):
        return v
    return _clean(str(v), tmp)


def _stable(tool: str, r):
    """kicad-cli's DRC lists its violations in a different order on each run: sort them."""
    if tool in ("drc_violations", "run_drc") and isinstance(r, dict):
        for k in ("violations", "details", "unconnected_details", "parity_details"):
            if isinstance(r.get(k), list):
                items = [{f: x for f, x in v.items() if f != "index"} if isinstance(v, dict) else v for v in r[k]]
                r[k] = sorted(items, key=lambda v: json.dumps(v, sort_keys=True))
    return r


def outputs(name: str) -> dict:
    """{tool: output} for one board, run on a fresh copy of its folder."""
    sys.path.insert(0, str(ROOT))
    import kicad_mcp  # noqa: F401  (registers every tool)
    from kicad_mcp import app
    src = ROOT / BOARDS[name]
    out = {}
    tmp = Path(tempfile.mkdtemp(prefix="kicad_golden_"))
    try:
        board = tmp / src.parent.name / src.name
        shutil.copytree(src.parent, board.parent)
        app.forget()
        for tool in TOOLS:
            try:
                r = app._ALL[tool][0](str(board))
            except Exception as e:  # noqa: BLE001  (an error is an output too)
                r = {"error": f"{type(e).__name__}: {e}"}
            # the temp folder as given and as resolved (macOS /var -> /private/var), and Windows' escaping
            r = _clean(_clean(r, str(tmp.resolve())), str(tmp))
            out[tool] = _stable(tool, json.loads(json.dumps(r).replace(json.dumps(str(tmp))[1:-1], "<TMP>")))
    finally:
        app.forget()
        shutil.rmtree(tmp, ignore_errors=True)
    return out


def main():
    os.chdir(tempfile.gettempdir())     # tools that write next to the working folder write nowhere in the repo
    for name in BOARDS:
        (HERE / f"{name}.json").write_text(json.dumps(outputs(name), indent=1, sort_keys=True) + "\n",
                                           encoding="utf-8")
        print("recorded", name)


if __name__ == "__main__":
    main()

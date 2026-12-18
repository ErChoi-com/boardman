"""Only kicad_mcp/kicad/_pcbnew.py may import pcbnew (plan: one door to KiCad).

Code still moves there step by step, so the files outside kicad_mcp/kicad/ that import pcbnew today are
listed below. The list must match exactly: a new importer fails, and so does a listed file that no
longer imports pcbnew (take it off the list, so the list only ever shrinks)."""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCANNED = ("kicad_mcp", "modelgen", "partscore", "benchmarks", "server.py", "tests")
INSIDE = "kicad_mcp/kicad/"
DOOR = "kicad_mcp/kicad/_pcbnew.py"

# files outside kicad_mcp/kicad/ that import pcbnew today; shrinks as code moves into kicad_mcp/kicad/
ALLOWED = set("""
benchmarks/route_bench.py
kicad_mcp/_copper/pcb/workers/guided_board.py
kicad_mcp/_fill_worker.py
kicad_mcp/app.py
kicad_mcp/bench_web.py
kicad_mcp/board.py
kicad_mcp/board_repair.py
kicad_mcp/board_shapes.py
kicad_mcp/calculators.py
kicad_mcp/copper_check.py
kicad_mcp/courtyard.py
kicad_mcp/custom_parts.py
kicad_mcp/edge_check.py
kicad_mcp/explore_pcb.py
kicad_mcp/exports.py
kicad_mcp/fab.py
kicad_mcp/footprint_editor.py
kicad_mcp/gerber_view.py
kicad_mcp/highspeed.py
kicad_mcp/image_convert.py
kicad_mcp/layout.py
kicad_mcp/layout_checks.py
kicad_mcp/panelize.py
kicad_mcp/pcb_extra.py
kicad_mcp/pcb_models_stackup.py
kicad_mcp/pcb_more.py
kicad_mcp/pcb_vias_arcs.py
kicad_mcp/project.py
kicad_mcp/routing.py
kicad_mcp/rules.py
kicad_mcp/sch_project_more.py
kicad_mcp/specctra.py
kicad_mcp/sync.py
tests/test_board_e2e.py
tests/test_board_shapes.py
tests/test_custom_parts.py
tests/test_edge_check.py
tests/test_explore_pcb.py
tests/test_exports.py
tests/test_fab_freshness.py
tests/test_fab_limits.py
tests/test_fab_silk_labels.py
tests/test_gerber_view.py
tests/test_image_convert.py
tests/test_layout_checks.py
tests/test_layout_rules.py
tests/test_net_names.py
tests/test_panelize.py
tests/test_pcb_models_stackup.py
tests/test_pcb_more.py
tests/test_pcb_vias_arcs.py
tests/test_place_anneal.py
tests/test_rules.py
tests/test_sch_project_more.py
tests/test_specctra.py
tests/test_stateful_board.py
tests/test_tidy_silkscreen.py
""".split())


def _touches_pcbnew(tree: ast.AST) -> bool:
    """import pcbnew [as X], from pcbnew[.sub] import ..., anywhere in the file (functions too), or
    importlib.import_module("pcbnew") / __import__("pcbnew")."""
    def is_pcbnew(name):
        return isinstance(name, str) and name.split(".")[0] == "pcbnew"
    for n in ast.walk(tree):
        if isinstance(n, ast.Import) and any(is_pcbnew(a.name) for a in n.names):
            return True
        if isinstance(n, ast.ImportFrom) and not n.level and is_pcbnew(n.module):
            return True
        if isinstance(n, ast.Call) and n.args and isinstance(n.args[0], ast.Constant) and is_pcbnew(n.args[0].value):
            f = n.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            if name in ("import_module", "__import__"):
                return True
    return False


def _parsed(f: Path):
    try:
        return ast.parse(f.read_text(encoding="utf-8-sig"), str(f))
    except SyntaxError:         # not Python that can run (tests/TEMPLATE_test.py has <placeholders>)
        return ast.Module(body=[], type_ignores=[])


def _importers() -> set[str]:
    files = []
    for s in SCANNED:
        p = ROOT / s
        files += [p] if p.is_file() else [f for f in p.rglob("*.py") if "__pycache__" not in f.parts]
    return {f.relative_to(ROOT).as_posix() for f in files if _touches_pcbnew(_parsed(f))}


def test_detector():
    """catches: a form of importing pcbnew that the scan misses."""
    for src in ("import pcbnew", "import pcbnew as P", "from pcbnew import BOARD", "import os, pcbnew.foo",
                "def f():\n    import pcbnew", "importlib.import_module('pcbnew')", "__import__('pcbnew')"):
        assert _touches_pcbnew(ast.parse(src)), src
    for src in ("import pcbnew_x", "from . import pcbnew", "x = 'pcbnew'", "import_module('os')"):
        assert not _touches_pcbnew(ast.parse(src)), src


def test_pcbnew_only_behind_the_kicad_door():
    """catches: pcbnew imported in a new place, a moved file left on the list, or a kicad_mcp/kicad/
    module other than _pcbnew.py importing it."""
    found = _importers()
    outside = {f for f in found if not f.startswith(INSIDE)}
    new, gone = sorted(outside - ALLOWED), sorted(ALLOWED - outside)
    assert not new, f"these files now import pcbnew; go through kicad_mcp/kicad/ instead: {new}"
    assert not gone, f"these files no longer import pcbnew; remove them from ALLOWED in {Path(__file__).name}: {gone}"
    inside = sorted(f for f in found if f.startswith(INSIDE) and f != DOOR)
    assert not inside, f"only {DOOR} may import pcbnew inside {INSIDE}: {inside}"

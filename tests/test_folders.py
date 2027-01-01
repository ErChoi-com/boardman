"""The folders of kicad_mcp/ use each other in one direction only: MAP.md's order, lowest first.

Why: the package was one flat folder in which modules imported each other in circles, hidden by imports inside
functions. Every import counts here, those inside functions too. STILL_UPWARD holds the links that were there
when the folders were made: it may only shrink.
"""
from __future__ import annotations

import ast
import builtins
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "kicad_mcp"
ORDER = ("kicad", "calc", "bake", "sch", "pcb", "lib", "checks", "datasheets", "silicon", "sim", "generated_tests", "output", "design", "explore")
STILL_UPWARD = {
    ("sch.sch_project_more", "output.fab"),
    ("pcb.board_repair", "checks.cli_tools"), ("pcb.pcb_vias_arcs", "checks.cli_tools"), ("pcb.pcb_more", "checks.cli_tools"),
    ("pcb.guided_route", "checks.power_widths"),
    ("pcb.pcb_models_stackup", "lib.footprint_editor"),
    ("checks.design_check", "generated_tests.circuit_props"), ("checks.design_check", "output.fab"),
    ("silicon.build", "sim.fwsim"), ("silicon.renode", "sim.firmware"), ("silicon.renode", "sim.renode_parts"),
}

# modules of one folder that import each other in a circle; it may only shrink too
IN_A_LOOP = {
    "pcb": {"guided_route", "pour_vias"},
    "sch": {"hierarchy", "sch_power", "sch_project_more", "sch_router", "schematic"},
    "checks": {"analog_check", "bus_checks", "check_voltages", "copper_check", "design_check", "signals",
               "simulate", "spice_measure", "spice_study", "stress"},
    "silicon": {"check", "later"},
    "sim": {"backend_renode", "bench", "bench_worker", "cosim", "firmware", "fw_run", "renode_parts"},
    "explore": {"explore_pcb", "layout_checks"},
}


def _imports(path: Path, pkg: Path) -> set[tuple[str, ...]]:
    """What the module imports from the package, as (folder, module) or (module at the top,)."""
    here = path.relative_to(pkg).parts[:-1]
    out = set()
    for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(n, ast.ImportFrom):
            base = n.module.split(".") if n.module else []
            if n.level:
                base = [*here[:len(here) - n.level + 1], *base]
            elif base[0] == "kicad_mcp":
                base = base[1:]
            else:
                continue
            out |= {tuple([*base, a.name][:2]) for a in n.names}
        elif isinstance(n, ast.Import):
            out |= {tuple(a.name.split(".")[1:3]) for a in n.names if a.name.startswith("kicad_mcp.")}
    return out


def _upward(pkg: Path) -> set[tuple[str, str]]:
    """The links from a folder to a higher one, or from a folder to a module at the package's top (app and answer apart)."""
    out = set()
    for folder in ORDER:
        for p in sorted((pkg / folder).rglob("*.py")):
            for to in _imports(p, pkg):
                if to[0] in ORDER:
                    up = ORDER.index(to[0]) > ORDER.index(folder)
                else:
                    up = to[0] not in ("app", "answer", "installed") and not to[0].startswith("_")   # _copper, _mixelpixx: vendored, below all
                if up:
                    out.add((".".join(p.relative_to(pkg).with_suffix("").parts), ".".join(to)))
    return out


def test_folders_only_use_lower_ones(work):
    up = _upward(PKG)
    assert not up - STILL_UPWARD, f"a folder uses a higher one (order: {' < '.join(ORDER)}): {sorted(up - STILL_UPWARD)}"
    assert not STILL_UPWARD - up, f"no longer there, take them off STILL_UPWARD: {sorted(STILL_UPWARD - up)}"


def _loops(folder: str, pkg: Path) -> set[str]:
    """The folder's modules that can reach themselves through its other modules. A package in the folder counts as one module."""
    uses: dict[str, set] = {}
    for p in (pkg / folder).rglob("*.py"):
        name = p.relative_to(pkg / folder).with_suffix("").parts[0]
        uses.setdefault(name, set()).update(to[1] for to in _imports(p, pkg) if len(to) == 2 and to[0] == folder and (to[1] != name or p.parent == pkg / folder))

    def reaches(start: str) -> set[str]:
        seen, todo = set(), [start]
        while todo:
            for m in uses.get(todo.pop(), ()):
                if m not in seen:
                    seen.add(m)
                    todo.append(m)
        return seen
    return {m for m in uses if m in reaches(m)}


def test_modules_of_a_folder_dont_import_each_other_in_a_circle(work):
    for folder in ORDER:
        now, was = _loops(folder, PKG), IN_A_LOOP.get(folder, set())
        assert not now - was, f"{folder}/: new in a circle of imports: {sorted(now - was)}"
        assert not was - now, f"{folder}/: out of the circle, take them off IN_A_LOOP: {sorted(was - now)}"


def test_every_module_is_in_a_folder_of_the_map(work):
    """Catches a new module put loose into the package, or a folder MAP.md doesn't have."""
    top = {"__init__", "installed", "on_demand", "app", "answer", "compact", "families", "several", "tool_profiles", "recipes",
           "bench", "fw_chips", "fwsim", "design_check"}      # the last four forward addresses that people use: they must stay
    now = {p.stem for p in PKG.glob("*.py")}
    assert now == top, f"put into a folder (MAP.md): {sorted(now - top)}; gone: {sorted(top - now)}"
    folders = {p.parent.name for p in PKG.glob("*/__init__.py") if not p.parent.name.startswith("_")}
    assert folders == set(ORDER)
    named = set(re.findall(r"^- `(\w+)/`", (ROOT / "MAP.md").read_text(encoding="utf-8"), re.M))
    assert set(ORDER) <= named, f"not in MAP.md: {sorted(set(ORDER) - named)}"
    told = (ROOT / "docs" / "modules.md").read_text(encoding="utf-8")
    untold = [str(p.relative_to(PKG)) for f in ORDER for p in sorted((PKG / f).rglob("*.py"))
              if p.stem != "__init__" and not re.search(rf"\b{p.stem}\.py", told)]
    assert not untold, f"no line in docs/modules.md: {untold}"


def test_the_scan_sees_an_upward_import_inside_a_function(work):
    for folder in ORDER:
        (work / folder).mkdir()
    (work / "calc" / "a.py").write_text("def f():\n    from ..checks.b import c\n    from .. import recipes\n", encoding="utf-8")
    (work / "kicad" / "d.py").write_text("import kicad_mcp.sim.e\nfrom kicad_mcp.lib import f\nfrom pathlib import Path\n",
                                         encoding="utf-8")
    (work / "checks" / "b.py").write_text("from ..calc import a\nfrom ..app import mcp\nc = 1\n", encoding="utf-8")
    (work / "sim" / "deep").mkdir()
    (work / "sim" / "deep" / "g.py").write_text("from ...output import h\nfrom ..i import j\n", encoding="utf-8")
    assert _upward(work) == {("sim.deep.g", "output.h"), ("calc.a", "checks.b"), ("calc.a", "recipes"), ("kicad.d", "sim.e"),
                             ("kicad.d", "lib.f")}


def _unknown_names(source: str) -> set[str]:
    """Names a module reads that nothing in it defines anywhere: an import left out shows only when that line runs."""
    asked, known = set(), {*dir(builtins), "__file__", "__builtins__"}
    for n in ast.walk(ast.parse(source)):
        if isinstance(n, ast.Name):
            (asked if isinstance(n.ctx, ast.Load) else known).add(n.id)
        elif isinstance(n, ast.arg):
            known.add(n.arg)
        elif isinstance(n, ast.alias):
            known.add((n.asname or n.name).split(".")[0])
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.ExceptHandler, ast.MatchAs, ast.MatchStar)):
            known.add(n.name)
        elif isinstance(n, ast.MatchMapping):
            known.add(n.rest)
    return asked - known


def test_every_name_a_module_reads_is_defined_in_it():
    assert _unknown_names("import re\ndef f(a):\n    return [S.x for b in re.findall(a)]\n") == {"S"}
    missing = {str(p.relative_to(ROOT)): names for p in PKG.rglob("*.py") if "data" not in p.relative_to(PKG).parts
               and (names := _unknown_names(p.read_text(encoding="utf-8")))}
    assert not missing, missing

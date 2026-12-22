"""Every tool, and every public function of the firmware and modelgen modules, is called by a test or is
on the list of known gaps, which only gets shorter; and no test or README line names a tool that is gone.

Why: with 340+ tools, one added without a test (or a test left calling a renamed one inside a
try) looks like any other green run. The check reads source only, so it runs without KiCad; the
planted repos below check that it sees each kind of call and doesn't take a mention for one.
"""
from __future__ import annotations

import functools
import textwrap
from pathlib import Path

from quality import xref as X

ROOT = Path(__file__).resolve().parents[1]
MAX_GAPS = 92      # the length of quality/untested.txt: lower it with the list, never raise it
README_OTHER = {"hello_world"}      # Zephyr's sample program


@functools.lru_cache(maxsize=None)
def _here():
    return X.report(ROOT)


def _listed() -> list[str]:
    lines = (ROOT / "tests" / "quality" / "untested.txt").read_text(encoding="utf-8").splitlines()
    return [ln for ln in lines if ln and not ln.startswith("#")]


def test_everything_without_a_test_is_a_known_gap(work):
    """Catches: a tool added with no test, a tool's only test deleted, and a gap entry kept after its
    test was written (which would hide losing that test later)."""
    r, listed = _here(), _listed()
    assert len(r.repo.tools) > 300 and len(r.repo.functions) > 100, "the scan found too few targets"
    gaps = set(r.untested())
    assert not gaps - set(listed), f"no test calls: {sorted(gaps - set(listed))}"
    assert not set(listed) - gaps, f"tested or gone, delete from quality/untested.txt: {sorted(set(listed) - gaps)}"
    assert len(listed) == len(set(listed)) == MAX_GAPS, f"{len(listed)} gaps listed, MAX_GAPS is {MAX_GAPS}"


def test_the_tools_found_in_the_source_are_the_registry(work):
    """Catches: a way of registering tools or families the scan doesn't know, so that a tool is never asked for."""
    import unittest
    try:
        import kicad_mcp  # noqa: F401
    except ModuleNotFoundError as e:
        if e.name in ("wx", "pcbnew"):
            raise unittest.SkipTest("needs KiCad's Python") from e
        raise
    from kicad_mcp import app
    r = _here()
    assert r.repo.families == app.FAMILIES
    assert set(r.repo.tools) == set(app._ALL) - set(app.FAMILIES)


def test_tests_name_only_what_exists(work):
    """Catches: a test calling a tool, or importing a function, that was renamed or removed."""
    assert not _here().unknown, _here().unknown


def test_the_readme_names_only_what_exists(work):
    """Catches: a README line that names a removed tool, or a family kind the server refuses."""
    r = _here()
    stale = [u for u in X.readme_unknown(r.repo, ROOT / "README.md") if u.split()[-1] not in README_OTHER]
    assert not stale, f"README names what no code has: {stale}"


# ------------------------------------------------------------------ planted repos

BOARD = """
    from .app import mcp
    @mcp.tool()
    def add_via(board_path, x_mm):
        return _helper()
    @mcp.tool(name="add_zone")
    def zone_tool(board_path):
        return 1
    def _helper():
        return inner()
    def inner():
        return 2
"""


def _plant(work, test: str, readme: str = "", **files) -> X.Report:
    """A small repo with two tools (add_via, add_zone), a family `add`, sch_apply and the given test."""
    base = {
        "kicad_mcp/__init__.py": "from . import board, families", "kicad_mcp/app.py": "mcp = _ALL = family = call_family = None",
        "kicad_mcp/board.py": BOARD,
        "kicad_mcp/families.py": """
            from .app import _ALL, family
            family("add", "doc", {n[4:]: n for n in _ALL if n.startswith("add_")})""",
        "kicad_mcp/batch.py": """
            from . import board as bd
            from .app import mcp
            _OPS = {"via": (bd.add_via, {}), "pour": (bd.zone_tool, {"at": None})}
            @mcp.tool()
            def sch_apply(schematic_path, ops): ...""",
        "kicad_mcp/firmware.py": "def pins(path): ...\ndef _private(): ...",
        "modelgen/gen/common.py": "def main(a): ...\ndef read(p): ...",
        "tests/test_x.py": test, "README.md": readme, **files}
    for name, text in base.items():
        p = work / "repo" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(text), encoding="utf-8")
    return X.report(work / "repo")


def _covered(r: X.Report) -> set[str]:
    return {r.label(t) for t in r.repo.targets} - set(r.untested())


CALLS = {     # test source -> what it covers
    "from kicad_mcp.board import add_via as f\ndef test_a(): f('b', 1)": {"add_via"},
    "from kicad_mcp import board as B\nfrom quality import properties as P\ndef test_a(): P.idempotent(B.add_via, None)": {"add_via"},
    "import kicad_mcp\ndef test_a(): kicad_mcp.board.zone_tool('b')": {"add_zone"},
    "from kicad_mcp import board\nB = board\ndef test_a(): B.add_via(1, 2)": {"add_via"},
    "def _B():\n    from kicad_mcp import board\n    return board\ndef test_a():\n    B = _B()\n    B.add_via(1, 2)": {"add_via"},
    "from kicad_mcp import board as B\ndef test_a(): getattr(B, 'add_via')(1, 2)": {"add_via"},
    "from kicad_mcp import board as B\nK = ['via']\ndef test_a():\n    for k in K: getattr(B, f'add_{k}')(1, 2)": {"add_via"},
    "async def test_a(s): await s.call_tool('add_zone', {})": {"add_zone"},
    "from kicad_mcp.app import call_family\ndef test_a(): call_family('add', via={'x_mm': 1})": {"add_via"},
    "async def test_a(s): await s.call_tool('add', {'zone': {}})": {"add_zone"},
    "async def main(s):\n    async def call(tool, **kw): return await s.call_tool(tool, kw)\n"
    "    for t, a in [('add_via', 1), ('add_zone', 2)]: await call(t, a=a)\nmain(None)": {"add_via", "add_zone"},
    "from kicad_mcp.batch import sch_apply\ndef test_a():\n    ops = [{'op': 'pour'}]\n    sch_apply('s', ops)": {"add_zone", "sch_apply"},
    "import common\nfrom kicad_mcp import firmware as F\ndef _h(): return F.pins(common.read('p'))\ndef test_a(): _h()":
        {"firmware.pins", "modelgen.gen.common.read"},
    "from helpers import _B\ndef test_a(): _B().add_via(1, 2)": {"add_via"},
    "import helpers as C\ndef test_a(): C.run_script('common.py', 1)": {"modelgen.gen.common.main"},
}
MENTIONS = [  # none of these runs a tool
    '"""add_via and add_zone"""\ndef test_a(): assert "add_via" in "add_via add_zone"',
    "from kicad_mcp.board import add_via\ndef test_a(): assert add_via.__doc__",
    "from kicad_mcp import board as B\nimport inspect\ndef test_a(): inspect.signature(B.add_via)",
    "from kicad_mcp import board as B\ndef _unused(): B.add_via(1, 2)\ndef test_a(): pass",
    "from kicad_mcp import board as B\ndef test_a(B): B.add_via(1, 2)",
]


def test_each_kind_of_call_is_seen(work):
    """Catches: a way tests reach a tool that the check misses, which would report a tested tool as a gap."""
    for i, (src, want) in enumerate(CALLS.items()):
        r = _plant(work / str(i), src, **{
            "tests/helpers.py": "def run_script(name, *a): ...\ndef _B():\n    from kicad_mcp import board\n    return board"})
        assert _covered(r) == want, (src, _covered(r))
        assert not r.unknown, (src, r.unknown)


def test_a_mention_is_not_a_call(work):
    """Catches: a name in a docstring or a comparison, a function no test runs, or a parameter that hides
    the import, counted as a test of the tool."""
    for i, src in enumerate(MENTIONS):
        assert _covered(_plant(work / str(i), src)) == set(), src


def test_a_gap_names_the_tested_function_that_reaches_it(work):
    """Catches: a helper reported as reached when its caller has no test, or the chain cut at a private function."""
    files = {"kicad_mcp/firmware.py": "def pins(path): return _mid()\ndef _mid(): return low()\ndef low(): ...\ndef alone(): return low()"}
    r = _plant(work / "a", "from kicad_mcp import firmware as F\ndef test_a(): F.pins('p')", **files)
    assert r.reached_from(("kicad_mcp.firmware", "low")) == "firmware.pins"
    r = _plant(work / "b", "def test_a(): pass", **files)
    assert r.reached_from(("kicad_mcp.firmware", "low")) == "" and "firmware.low" in r.untested()


def test_names_that_do_not_exist_are_reported(work):
    """Catches: a renamed tool still called by name, a family kind or an imported function that is gone, a
    README line naming a removed tool."""
    for i, (src, name) in enumerate({
            "async def test_a(s): await s.call_tool('add_vias', {})": "add_vias",
            "from kicad_mcp.app import call_family\ndef test_a(): call_family('add', vias={})": "add.vias",
            "from kicad_mcp.board import gone": "kicad_mcp.board.gone",
            "def test_a():\n    from kicad_mcp.board import gone": "kicad_mcp.board.gone",
            "from kicad_mcp import board as B\ndef test_a(): B.gone()": "kicad_mcp.board.gone"}.items()):
        r = _plant(work / str(i), src)
        assert [u.split()[-1] for u in r.unknown] == [name], (src, r.unknown)
        assert r.unknown[0].startswith("tests/test_x.py:"), r.unknown
    r = _plant(work / "readme", "", readme="add_via, add.zone, add(zone={}) and board_path of test_x.py\n"
               "add_vias, add.vias, add(track={...})\n")
    assert X.readme_unknown(r.repo, r.repo.root / "README.md") == ["README.md:2 add_vias", "README.md:2 add.vias",
                                                                             "README.md:2 add.track"]
    late = {"kicad_mcp/__init__.py": "from . import families, board"}     # families.py sees no board tool yet
    r = _plant(work / "late", "", readme="add(zone={...})", **late)
    assert "add_zone" in r.repo.tools and r.repo.families == {"add": {}}, r.repo.families
    assert X.readme_unknown(r.repo, r.repo.root / "README.md") == ["README.md:1 add.zone"]

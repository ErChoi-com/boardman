"""A DRC or ERC reads only the libraries its design uses, and says exactly what it would have said with all of them.

Why: kicad-cli loads every installed library before each check, 3 s of a 3.5 s DRC. The check now gets a settings folder
listing the design's own few. The danger is a check that goes quiet: a footprint or symbol whose library isn't listed
is reported as missing or, worse, no longer compared.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from kicad_mcp import app
from kicad_mcp.kicad import lib_config as L
from kicad_mcp.kicad import sexpr as S
from kicad_mcp.pcb import board as B
from kicad_mcp.sch import schematic as SC
from kicad_mcp.checks.cli_tools import run_drc, run_erc
from kicad_mcp.kicad.lib_config import slim_config_home, used_parts


def _said(rep: dict) -> list:
    return sorted(json.dumps(v, sort_keys=True) for v in rep["details"])


def test_the_reports_are_the_same(project, board, monkeypatch):
    """A board and a sheet with faults that need the libraries to be seen (a changed footprint, a symbol that isn't the
    library's, one whose library doesn't exist), checked both ways."""
    B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R1", "1k", 110, 110)
    B.place_footprint(board, "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "U1", "x", 125, 120)
    text = Path(board).read_text(encoding="utf-8")
    at = text.index("(fp_line", text.index("SOIC-8_3.9x4.9mm"))
    Path(board).write_text(text[:at] + re.sub(r"\(start \S+", "(start 0.123", text[at:], count=1), encoding="utf-8")
    app.forget(board)
    sch = project["schematic"]
    SC.add_symbol(sch, "Device:R", 50.8, 50.8, value="1k", ref="R1", footprint="Resistor_SMD:R_0603_1608Metric")
    SC.add_symbol(sch, "Device:C", 76.2, 50.8, value="1u", ref="C1", footprint="No_Such_Library:C_0603")
    slim = run_drc(board, max_items=None), run_erc(sch, max_items=None)
    monkeypatch.setenv("KICAD_MCP_FULL_LIBS", "1")
    assert app.cli_env(["pcb", "drc", board]) is None
    full = run_drc(board, max_items=None), run_erc(sch, max_items=None)
    assert [_said(x) for x in slim] == [_said(x) for x in full]
    assert any("No_Such_Library" in s for s in _said(full[1])), "the sheet shows no library fault: the test proves nothing"


def test_only_checks_get_the_short_list_and_only_what_is_used(board):
    B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R1", "1k", 110, 110)
    assert "Resistor_SMD" in used_parts(Path(board))
    assert app.cli_env(["pcb", "export", "gerbers", board]) is None
    home = Path(app.cli_env(["pcb", "drc", board])["KICAD_CONFIG_HOME"])
    table = (home / app.KICAD_CONFIG.name / "fp-lib-table").read_text(encoding="utf-8")
    assert '"Resistor_SMD"' in table and "Package_SO" not in table


def test_a_small_copy_holds_what_is_used_and_what_that_is_made_from(work):
    """A symbol derived from another is nothing without it. A library laid out another way, or a name with a quote in it, is
    left whole: a part that is there must not be told missing."""
    lib = work / "L.kicad_sym"
    one = '\t(symbol "{0}"\n\t\t{1}\n\t\t(symbol "{0}_1_1"\n\t\t\t(pin)\n\t\t)\n\t)\n'
    text = '(kicad_symbol_lib\n\t(version 1)\n' + "".join(one.format(n, x) for n, x in (
        ("Base", "(pin_names)"), ("Other", "(pin_names)"), ("Kid", '(extends "Base")'), ("Kid2", '(extends "Other")'))) + ")\n"
    lib.write_bytes(text.encode())
    some = L._symbols(lib, {"Kid", "Nowhere"}).decode()
    assert re.findall(r'^\t\(symbol "(.*)"', some, re.M) == ["Kid", "Base"]
    assert S.block_end(some, 0) == len(some) - 1 and some.startswith(text[:text.index("\t(symbol")])
    lib.write_bytes(text.replace("\n", "\r\n").encode())
    assert L._symbols(lib, {"Kid"}) is None
    row = f'(lib (name "L")(type "KiCad")(uri "{lib.as_posix()}")(options "")(descr ""))'
    assert L._files_read(row, {"Kid"}, {}) == (lib,) and L._files_read(row, {'3\\"'}, {}) == ()


def test_a_library_that_changed_is_copied_again(board, work, monkeypatch):
    """Fails if a footprint edited in a library of the global table is compared with its copy from before."""
    cfg, lib = work / "cfg" / "10.0", work / "Mine.pretty"
    cfg.mkdir(parents=True)
    lib.mkdir()
    (lib / "R.kicad_mod").write_text("(footprint one)", encoding="utf-8")
    (lib / "Unused.kicad_mod").write_text("(footprint two)", encoding="utf-8")
    for name in ("fp-lib-table", "sym-lib-table"):
        (cfg / name).write_text(f'({name.replace("-", "_")}\n  (lib (name "Mine")(type "KiCad")(uri "${{HERE}}/Mine.pretty")(options "")(descr ""))\n)\n',
                                encoding="utf-8")
    monkeypatch.setenv("HERE", str(work))
    Path(board).write_text(Path(board).read_text(encoding="utf-8") + '\n"Mine:R"', encoding="utf-8")

    def copied():
        home = slim_config_home(Path(board), cfg, {})
        uri = re.search(r'uri "([^"]+)"', (home / "10.0" / "fp-lib-table").read_text(encoding="utf-8"))[1]
        return {f.name: f.read_text(encoding="utf-8") for f in Path(uri).iterdir()}
    assert copied() == {"R.kicad_mod": "(footprint one)"}
    (lib / "R.kicad_mod").write_text("(footprint three)", encoding="utf-8")
    assert copied() == {"R.kicad_mod": "(footprint three)"}


def test_a_table_it_cannot_follow_means_the_users_own_settings(board, work):
    """No table, or one that points at another it can't find: None, so kicad-cli runs as it always did."""
    cfg = work / "cfg" / "10.0"
    cfg.mkdir(parents=True)
    assert slim_config_home(Path(board), cfg, {}) is None
    for name in ("fp-lib-table", "sym-lib-table"):
        (cfg / name).write_text(f'({name.replace("-", "_")}\n  (version 7)\n  (lib (name "KiCad")(type "Table")'
                                '(uri "${NOWHERE}/t")(options "")(descr ""))\n)\n', encoding="utf-8")
    assert slim_config_home(Path(board), cfg, {}) is None


def test_a_sheet_that_lies_elsewhere_is_followed_and_an_old_copy_is_not(project, work):
    """A sheet in ../shared counts; a checkpoint of the design doesn't, nor does a sheet that shows itself."""
    root = Path(project["schematic"])
    (work / "shared").mkdir()
    sheet = '(property "Sheetfile" "{0}")'
    here = root.parent / "sub"
    here.mkdir(exist_ok=True)
    root.write_text(root.read_text(encoding="utf-8").rstrip()[:-1] + sheet.format("sub/a.kicad_sch") + "\n)\n", encoding="utf-8")
    (here / "a.kicad_sch").write_text(f'(kicad_sch (lib_id "LibA:x") {sheet.format("${KIPRJMOD}/../shared/b.kicad_sch")} {sheet.format("a.kicad_sch")})',
                                      encoding="utf-8")
    other = root.parent / "../shared/b.kicad_sch"
    other.parent.resolve().mkdir(parents=True, exist_ok=True)
    other.write_text('(kicad_sch (lib_id "LibB:y"))', encoding="utf-8")
    old = root.parent / ".checkpoints" / "1"
    old.mkdir(parents=True)
    (old / root.name).write_text('(kicad_sch (lib_id "LibOld:z"))', encoding="utf-8")
    got = used_parts(root)
    assert {"LibA", "LibB"} <= got.keys() and "LibOld" not in got
    assert {"LibA", "LibB"} <= used_parts(root.with_suffix(".kicad_pcb")).keys()

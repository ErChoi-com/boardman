"""KiCad checks a design once for each state of its files, and again as soon as any file that the check reads is another.

Why: a DRC of a finished board takes 2 to 8 s, and a try with pcb_apply asked four times for two states of the board. The danger
is an old report for a board that has changed: each kind of file is changed here, and KiCad must be started again.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from kicad_mcp import app
from kicad_mcp.checks.cli_tools import run_drc, run_erc
from kicad_mcp.design.batch import pcb_apply
from kicad_mcp.kicad import cli
from kicad_mcp.pcb import board as B
from kicad_mcp.pcb.pcb_more import _drc_json
from kicad_mcp.pcb.routing import add_zone
from kicad_mcp.sch import schematic as SC


def _started(monkeypatch) -> list:
    """The DRCs and ERCs that KiCad was really started for."""
    started, real = [], subprocess.run

    def run(cmd, *a, **k):
        if cmd[1:3] in (["pcb", "drc"], ["sch", "erc"]):
            started.append(cmd[2])
        return real(cmd, *a, **k)
    monkeypatch.setattr(subprocess, "run", run)
    cli._SAID.clear()
    return started


def _append(f: Path, text: str) -> None:
    f.write_text(f.read_text(encoding="utf-8").rstrip()[:-1] + text + ")\n", encoding="utf-8")


def test_a_check_is_asked_again_when_any_file_it_reads_has_changed(project, board, monkeypatch):
    here, checks = Path(board).parent, _started(monkeypatch)
    (lib := here / "Own.pretty").mkdir()
    part = lib / "P.kicad_mod"
    part.write_text('(footprint "P" (version 20241229) (generator "x") (layer "F.Cu"))\n', encoding="utf-8")
    (here / "fp-lib-table").write_text('(fp_lib_table\n  (version 7)\n  (lib (name "Own")(type "KiCad")(uri "${KIPRJMOD}/Own.pretty")'
                                       '(options "")(descr ""))\n)\n', encoding="utf-8")
    sheet, model = here / "frame.kicad_wks", here / "parts.lib"
    sheet.write_text("(page_layout (setup (textsize 1.5 1.5)(linewidth 0.15)(textlinewidth 0.15)))", encoding="utf-8")
    model.write_text("* models", encoding="utf-8")
    pro = Path(board).with_suffix(".kicad_pro")
    settings = json.loads(pro.read_text(encoding="utf-8"))
    settings.setdefault("pcbnew", {})["page_layout_descr_file"] = "frame.kicad_wks"
    pro.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    sch = Path(project["schematic"])
    SC.add_symbol(str(sch), "Device:R", 50.8, 50.8, value="1k", ref="R1")
    SC.set_symbol_field(str(sch), "R1", "Sim.Library", "parts.lib")
    first = run_drc(board)
    Path(first["report"]).unlink()
    assert run_drc(board) == first and Path(first["report"]).is_file() and checks == ["drc"]
    for change in (lambda: _append(Path(board), '(gr_text "x" (at 110 110) (layer "F.SilkS") (effects (font (size 1 1))))\n'),
                   lambda: _append(sch, '(text "x" (at 10 10 0) (effects (font (size 1 1))) (uuid "11111111-1111-4111-8111-111111111111"))\n'),
                   lambda: pro.write_text(json.dumps({**settings, "text_variables": {"A": "1"}}, indent=2), encoding="utf-8"),
                   lambda: Path(board).with_suffix(".kicad_dru").write_text("(version 1)\n", encoding="utf-8"),
                   lambda: part.write_text(part.read_text(encoding="utf-8") + "\n", encoding="utf-8"),
                   lambda: sheet.write_text("(page_layout (setup (textsize 1.5 1.5)(linewidth 0.15)(textlinewidth 0.2)))", encoding="utf-8"),
                   lambda: model.write_text("* other models", encoding="utf-8")):
        change()
        checks.clear()
        run_drc(board), run_drc(board), run_erc(str(sch)), run_erc(str(sch))
        assert checks == ["drc", "erc"]


def _poured(board) -> None:
    B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R1", "1k", 110, 110)
    B.set_board_outline(board, 100, 100, 20, 20)
    b = app.load(board)
    app.get_or_create_net(b, "GND")
    app.save(b, board)
    add_zone(board, "GND", "B.Cu")


def test_a_check_that_filled_the_pours_answers_for_the_board_it_saved(project, board, monkeypatch):
    _poured(board)
    checks = _started(monkeypatch)
    filled = run_drc(board, refill_zones=True)
    assert run_drc(board) == filled and len(_drc_json(board)["violations"]) == filled["violations"] and checks == ["drc"]
    run_drc(board, refill_zones=True)
    assert checks == ["drc"] * 2            # that one is asked for what it does to the file


def test_a_try_checks_each_state_of_the_board_once(project, board, monkeypatch):
    """The board before a try is the board after the last one, and a report with the pours just filled is also what KiCad says
    when it fills them itself. What an undone try answers is of the board that is there again."""
    _poured(board)
    checks = _started(monkeypatch)

    def move(x):
        return pcb_apply(board, [{"op": "move", "ref": "R1", "x_mm": x, "y_mm": 110}], fill=True, drc=True, undo_if_worse=True)
    assert move(111)["errors"] == [0, 0] and checks == ["drc"] * 2
    checks.clear()
    kept = move(112)
    assert "undone" not in kept and checks == ["drc"]
    checks.clear()
    off = move(100)                         # over the edge
    assert off["undone"] and off["errors"][1] > 0 and checks == ["drc"]
    assert off["drc"]["by_type"] == kept["drc"]["by_type"] and off["drc"]["details"] == off["drc"]["parity_details"] == [], "nothing is new there"

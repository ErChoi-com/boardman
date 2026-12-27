"""auto_layout_schematic's search over variants and its port flags never leave a sheet half drawn,
never lose a port and never move a flag to another pin."""
from __future__ import annotations

import itertools
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp import sch_autoplace as A
from kicad_mcp import schematic as SC
from kicad_mcp.project import create_project
from kicad_mcp.sync import get_netlist

_n = itertools.count()
NETS = {"LED_K": ["D1.1", "J1.2"], "LED_A": ["D1.2", "R1.1"]}
POWER = {"+3V3": ["R1.2", "J1.1"], "GND": ["J1.3"]}


def _sheet(work):
    sch = create_project(str(work / f"v{next(_n)}"), "t")["schematic"]
    SC.add_symbol(sch, "Connector_Generic:Conn_01x04", 50.8, 50.8, ref="J1")
    SC.add_symbol(sch, "Device:LED", 101.6, 50.8, ref="D1")
    SC.add_symbol(sch, "Device:R", 127.0, 50.8, ref="R1")
    return sch


def _groups(sch):
    return sorted(tuple(sorted(q for q in n["pins"] if not q.startswith("#"))) for n in get_netlist(sch)["nets"])


def test_the_result_names_the_variant_and_every_one_tried(work):
    sch = _sheet(work)
    out = A.auto_layout_schematic(sch, NETS, POWER, ["J1.4"])
    assert out["variant"] in {v["name"] for v in A.VARIANTS}
    assert out["tried"] and out["tried"][0]["variant"] == A.VARIANTS[0]["name"]
    assert all("cost" in t for t in out["tried"])
    assert ("D1.2", "R1.1") in _groups(sch) and ("D1.1", "J1.2") in _groups(sch)


def test_a_later_variant_that_fails_leaves_the_best_one_on_disk(work, monkeypatch):
    """Any error in a later variant (not only bad input), or in scoring it, costs nothing: the file
    holds the best variant so far, complete, and the result says what failed."""
    sch = _sheet(work)
    real = A._auto_layout_once
    calls = []

    def once(path, *a, **k):
        calls.append(k["_variant"]["name"])
        if len(calls) > 1:
            Path(path).write_text(Path(path).read_text(encoding="utf-8")[:500], encoding="utf-8")   # half a file
            raise RuntimeError("the second way broke")
        return real(path, *a, **k)
    monkeypatch.setattr(A, "_auto_layout_once", once)
    monkeypatch.setattr(A, "_drawing_cost", lambda path: (7, {"wires_cross": 1}))      # never clean: both are tried
    out = A.auto_layout_schematic(sch, NETS, POWER, ["J1.4"])
    assert len(calls) == 2 and out["variant"] == A.VARIANTS[0]["name"]
    assert "RuntimeError" in out["tried"][1]["failed"]
    assert ("D1.2", "R1.1") in _groups(sch) and ("D1.1", "J1.2") in _groups(sch)


def test_a_first_variant_that_fails_puts_the_sheet_back(work, monkeypatch):
    sch = _sheet(work)
    before = Path(sch).read_text(encoding="utf-8")

    def once(path, *a, **k):
        Path(path).write_text(before[:500], encoding="utf-8")
        raise RuntimeError("broke half way")
    monkeypatch.setattr(A, "_auto_layout_once", once)
    with pytest.raises(RuntimeError):
        A.auto_layout_schematic(sch, NETS, POWER, ["J1.4"])
    assert Path(sch).read_text(encoding="utf-8") == before


def test_a_port_name_on_two_pins_is_never_moved_by_name(work):
    """One port name on two pins of a sheet: taking 'the' flag of that name off one pin and putting
    it on the other would take a pin off its net. Such a flag is left where it is."""
    sch = _sheet(work)
    SC.label_pin(sch, "R1.1", "BUS", kind="global")
    SC.label_pin(sch, "D1.1", "BUS", kind="global")
    before = Path(sch).read_text(encoding="utf-8")
    assert A._replace_port_if_bad(sch, "global", "BUS", "bidirectional", "R1.1") is False
    assert Path(sch).read_text(encoding="utf-8") == before


def test_a_port_that_cannot_be_put_back_stays_where_it_was(work, monkeypatch):
    sch = _sheet(work)
    import re
    SC.label_pin(sch, "R1.2", "OUT", kind="global")
    x, y = map(float, re.search(r'\(global_label "OUT".*?\(at ([-\d.]+) ([-\d.]+)', Path(sch).read_text(encoding="utf-8"),
                                re.S).groups())
    for i, (dx, dy) in enumerate(((6.35, 0), (-6.35, 0), (0, 6.35), (0, -6.35))):   # a part wherever the flag points
        SC.add_symbol(sch, "Device:C", x + dx, y + dy, ref=f"C{i + 1}")
    before = Path(sch).read_text(encoding="utf-8")
    from kicad_mcp.sch_drawing_check import check_drawing
    assert any("OUT" in i["what"] for i in check_drawing(sch)["issues"] if i["kind"] == "text_overlap")

    def broken(*a, **k):
        raise ValueError("no room")
    monkeypatch.setattr(A, "_reattach_port", broken)
    assert A._replace_port_if_bad(sch, "global", "OUT", "bidirectional", "R1.2") is False
    assert Path(sch).read_text(encoding="utf-8") == before
    monkeypatch.undo()
    # and with the real re-attach, a flag that lay on a part ends where the check passes it, on the same net
    nets = _groups(sch)
    moved = A._replace_port_if_bad(sch, "global", "OUT", "bidirectional", "R1.2")
    assert moved is True
    assert Path(sch).read_text(encoding="utf-8").count('(global_label "OUT"') == 1 and _groups(sch) == nets


def test_shifting_a_sheet_keeps_every_connection_and_stays_in_the_frame(work):
    sch = _sheet(work)
    A.auto_layout_schematic(sch, NETS, POWER, ["J1.4"])
    nets = sorted((n["name"], tuple(sorted(n["pins"]))) for n in get_netlist(sch)["nets"])
    s = SC.Sch(sch)                                             # a note whose words look like a coordinate
    s.insert('(text "see (start 41 42) and (at 50 60)"\n\t\t(exclude_from_sim no)\n\t\t(at 60.96 40.64 0)\n'
             '\t\t(effects\n\t\t\t(font\n\t\t\t\t(size 1.27 1.27)\n\t\t\t)\n\t\t)\n\t\t(uuid "0b6c5b06-2f4d-4c0b-9d59-3d1c1e1b0001")\n\t)')
    s.save()
    out = A.shift_sheet(sch, 10.0, -5.0)                        # snapped to whole grid steps
    moved = Path(sch).read_text(encoding="utf-8")
    assert '"see (start 41 42) and (at 50 60)"' in moved and "(at 71.12 35.56 0)" in moved
    assert (out["dx_mm"], out["dy_mm"]) == (10.16, -5.08) and out["moved_items"] > 5
    assert sorted((n["name"], tuple(sorted(n["pins"]))) for n in get_netlist(sch)["nets"]) == nets
    before = Path(sch).read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="outside the frame"):
        A.shift_sheet(sch, 0, -500)
    assert Path(sch).read_text(encoding="utf-8") == before

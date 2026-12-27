"""One tool does each job, and what it replaced still answers.

The mistakes worth catching: a retired tool that stops answering (a script written last month breaks), a merged tool that
does less than the one it replaced, an argument dropped without a word, a message that names a tool nobody lists, and
the tool list growing back.
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401  (registers every tool)
from kicad_mcp import app
from plain_answer import plain

MOST_TOOLS = 52             # 49 today; 124 before the families took the single tools in
MOST_CHARACTERS = 90_000    # of the whole list as a client gets it: 83,000 today; 134,000 for less before


def call(tool, **args):
    return plain(json.loads("".join(b.text for b in asyncio.run(app.mcp.call_tool(tool, args)))))


def test_the_list_stays_short(work):
    tools = [t.model_dump(exclude_none=True) for t in asyncio.run(app.mcp.list_tools())]
    assert len(tools) <= MOST_TOOLS, sorted(t["name"] for t in tools)
    size = sum(len(json.dumps(t)) for t in tools)
    assert size <= MOST_CHARACTERS, size


def test_retired_tools_answer_and_are_not_listed(work):
    listed = {t.name for t in asyncio.run(app.mcp.list_tools())}
    assert app.REPLACED and not set(app.REPLACED) & listed
    for name in set(app.REPLACED) | {m for ks in app.RETIRED.values() for m in ks.values()}:
        assert app.mcp._tool_manager.get_tool(name) is not None, name
        assert kicad_mcp.tool_profiles.tool_help(name)["doc"], name
    for fam, kinds in app.RETIRED.items():
        assert not set(kinds) & set(app.FAMILIES.get(fam, {})), fam


def test_retired_calls_do_what_they_did(board):
    from kicad_mcp.pcb.board import place_footprint
    place_footprint(board, "Resistor_SMD:R_0805_2012Metric", "R1", "1k", 110, 120)
    old = call("add_via", board_path=board, x_mm=105, y_mm=105, net="A", size_mm=0.9, drill_mm=0.4)
    assert old["size_mm"] == 0.9
    for kind in ("via", "via_advanced"):        # the argument's old name on the kind that has a new one
        got = call("add", **{kind: {"board_path": board, "x_mm": 107, "y_mm": 105, "net": "A", "size_mm": 0.8, "drill_mm": 0.4}})
        assert 0.8 in got.values(), got
    assert len(call("list_tracks", board_path=board)) == call("list", tracks={"board_path": board, "kind": "via"})["count"] == 3
    assert [f["ref"] for f in call("find", footprints={"board_path": board, "ref": "^R1$"})] == ["R1"]
    assert call("list", footprints={"board_path": board}) == call("list_footprints", board_path=board)
    call("set", footprint_value={"board_path": board, "ref": "R1", "value": "2k2"})
    assert call("set", footprint_field={"board_path": board, "ref": "R1", "field": "Value", "value": "4k7"})
    assert call("list", footprints={"board_path": board, "value": "4k7"})[0]["ref"] == "R1"


def test_run_drc_picks_like_drc_violations(board):
    """Same count, same places in the report, whichever is asked."""
    from kicad_mcp.pcb.board import place_footprint
    from kicad_mcp.checks.cli_tools import run_drc
    from kicad_mcp.pcb.pcb_more import drc_violations
    for i, x in enumerate((110, 110.4, 130)):
        place_footprint(board, "Resistor_SMD:R_0805_2012Metric", f"R{i}", "1k", x, 120)
    whole = run_drc(board)
    assert whole["violations"] == sum(whole["by_type"].values()) > 1 and "index" not in whole["details"][0]
    kind = next(iter(whole["by_type"]))
    for pick in ({"types": [kind]}, {"severity": "error"}, {"severity": "warning"}):
        a = run_drc(board, **pick)
        report = json.loads(Path(a["report"]).read_text(encoding="utf-8"))["violations"]      # each run lists them in an order of its own
        key = lambda v: (v["type"], sorted(i["uuid"] for i in v["items"]))  # noqa: E731
        assert a["details"] and all(key(v) == key(report[v["index"]]) for v in a["details"])
        b = drc_violations(board, **pick)
        assert a["picked"] == b["count"] and a["violations"] == whole["violations"]
        assert sorted(map(key, a["details"])) == sorted(map(key, b["violations"]))
    with pytest.raises(ValueError, match="severity"):
        run_drc(board, severity="bad")


def test_schematic_graphic_draws_what_the_four_did(project):
    sch = project["schematic"]
    from kicad_mcp.sch import sch_graphics_variants as G
    style = {"stroke_width_mm": 0.3, "fill": "outline"}
    pairs = [(dict(kind="rectangle", points_mm=[[20, 20], [40, 30]]), G.add_schematic_rectangle(sch, [20, 20], [40, 30], **style)),
             (dict(kind="circle", points_mm=[[50, 50]], radius_mm=5), G.add_schematic_circle(sch, [50, 50], 5, **style)),
             (dict(kind="arc", points_mm=[[60, 60], [65, 55], [70, 60]]), G.add_schematic_arc(sch, [60, 60], [65, 55], [70, 60], **style)),
             (dict(kind="polyline", points_mm=[[1, 1], [5, 5], [9, 1]], closed=True), G.add_schematic_polyline(sch, [[1, 1], [5, 5], [9, 1]], True, **style))]
    for args, old in pairs:
        new = call("add", schematic_graphic={"schematic_path": sch, **args, **style})
        assert {k: v for k, v in new.items() if k != "uuid"} == {k: v for k, v in old.items() if k != "uuid"}
    for bad in (dict(kind="circle", points_mm=[[1, 1]]), dict(kind="arc", points_mm=[[1, 1], [2, 2]]), dict(kind="star", points_mm=[]),
                dict(kind="rectangle", points_mm=[[1, 1], [2, 2]], radius_mm=3)):
        with pytest.raises(ValueError):
            G.add_schematic_graphic(sch, **bad)


def test_an_argument_a_tool_has_not_got_is_refused(work):
    """Catches a misspelt width silently becoming the default width."""
    for tool, args in (("calc", {"trace_width": {"current_a": 2, "temp_rise": 10}}), ("calc_trace_width", {"current_a": 2, "temp_rise": 10}),
                       ("run_erc", {"schematic_path": "x.kicad_sch", "max_item": 3})):
        with pytest.raises(Exception, match=r"takes no .*did you mean '(temp_rise_c|max_items)'"):
            asyncio.run(app.mcp.call_tool(tool, args))


def test_texts_name_tools_as_they_are_listed(work):
    """Descriptions and errors, but not a path or a net that happens to hold an old name."""
    assert app.now_names("Use list_nets first") == "Use list(nets=...) first"
    for where in ("/x/list_nets/b", "/x/7-list_nets/b", "C:\\x\\list_nets", "/x/list_nets-2/b.kicad_pcb"):
        assert app.now_names(f"no board at {where}") == f"no board at {where}"
    assert app._advice({"net": "add_via", "fix": "add_via there"}) == {"net": "add_via", "fix": "add(via=...) there"}
    listed = {t.name for t in asyncio.run(app.mcp.list_tools())}
    old = set(app._ALL) - listed
    for name, (fn, *_r) in app._ALL.items():
        if name in listed:
            named = set(re.findall(r"(?<![\w./'\"])[a-z]+(?:_[a-z0-9]+)+(?![\w(/=:]|\.\w)", fn.__doc__ or "")) & old - set(app.FAMILIES.get(name, ()))
            assert not named, f"{name}: its description names {sorted(named)}"
    with pytest.raises(Exception, match=r"list\(footprint_libraries=\.\.\.\)"):
        asyncio.run(app.mcp.call_tool("get", {"library_footprint": {"footprint": "NoSuchLib:R"}}))


def test_label_pin_reaches_every_unit(project):
    """label_unit_pin was for a pin on a part's second unit: label_pin finds it too."""
    sch = project["schematic"]
    call("add", symbol_units={"schematic_path": sch, "lib_id": "Amplifier_Operational:LM358", "x_mm": 100, "y_mm": 100, "ref": "U1"})
    for pin in ("U1.7", "U1.8", "U1.1"):
        assert call("connect", label={"schematic_path": sch, "pin": pin, "net": f"N{pin[-1]}"})["pin"] == pin
    pins = call("get", symbol_pins={"schematic_path": sch, "ref": "U1"})
    assert {p["pin"] for p in pins} == {f"U1.{i}" for i in range(1, 9)}
    assert {p["pin"] for p in call("get", unit_pins={"schematic_path": sch, "ref": "U1"})} == {p["pin"] for p in pins}


def test_library_footprint_reads_kicads_own(work):
    got = call("get", library_footprint={"footprint": "Resistor_SMD:R_0805_2012Metric"})
    was = call("footprint_info", footprint="Resistor_SMD:R_0805_2012Metric")
    assert len(got["pads"]) == len(was["pads"]) == 2 and got["courtyard_mm"] == was["courtyard_mm"]


def test_only_a_design_that_exists_is_opened_in_kicad(work, monkeypatch):
    """Catches: KiCad started on a name that is no file (it then held the folder it was started in), the program's Windows name
    on Linux, and an editor that writes into the server's own output, which carries its messages."""
    from kicad_mcp.design import project
    started = []

    class Editor:
        def __init__(self, cmd, **kw):
            started.append((Path(cmd[0]), cmd[1:], kw))

        def poll(self):
            return None
    monkeypatch.setattr(project.subprocess, "Popen", Editor)
    (work / "notes.txt").write_text("x", encoding="utf-8")
    for bad, error in (("external", ValueError), (str(work / "notes.txt"), ValueError), (str(work / "b.kicad_pcb"), FileNotFoundError)):
        with pytest.raises(error):
            project.open_in_kicad(bad)
    assert not started
    for name, program in (("a.kicad_pcb", "pcbnew"), ("a.kicad_sch", "eeschema"), ("a.kicad_pro", "kicad")):
        (work / name).write_text("", encoding="utf-8")
        project.open_in_kicad(str(work / name))
        exe, args, kw = started.pop()
        assert exe.stem == program and exe.is_file() and args == [str((work / name).resolve())]
        assert kw["stdin"] == kw["stdout"] == kw["stderr"] == project.subprocess.DEVNULL
    project._opened.clear()

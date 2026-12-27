"""What a client reads back: compact JSON, tools under the names it can call, and no option dropped in silence.

Why: answers went out indented (two thirds of a routing report was spaces), errors and hints named tools that are no
longer listed ('Try search_symbols'), and an argument a tool doesn't have was ignored, so a misspelt option looked as
if it had been used.
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import kicad_mcp  # noqa: F401
from kicad_mcp import app
from kicad_mcp.app import mcp


def _tools():
    return {t.name: t for t in mcp._tool_manager.list_tools()}


def _call(name, **args) -> str:
    out = asyncio.run(mcp.call_tool(name, args))
    blocks = out[0] if isinstance(out, tuple) else out
    assert len(blocks) == 1
    return blocks[0].text


def _refused(name, **args) -> str:
    try:
        _call(name, **args)
    except Exception as e:  # noqa: BLE001 - FastMCP wraps what the tool raised
        return str(e)
    raise AssertionError(f"{name} took {args}")


def test_answers_are_one_line_of_json(project):
    """A dict and a list both come as JSON on a single line, no space after its commas."""
    for name, args in (("tool_groups", {}), ("check", {"schematic_lint": {"schematic_path": project["schematic"]}})):
        if name == "check" and "schematic_lint" not in app.FAMILIES["check"]:
            continue
        text = _call(name, **args)
        assert json.loads(text) is not None and "\n" not in text and '", "' not in text


def test_an_argument_the_tool_does_not_have_is_refused_with_the_near_one(board):
    """For a plain tool and for one kind of a family; the board isn't touched."""
    before = Path(board).read_bytes()
    assert "'effrt' (did you mean 'effort'?)" in _refused("auto_place", board_path=board, effrt=2)
    say = _refused("add", zone={"board_path": board, "net": "GND", "layr": "B.Cu"})
    assert "add.zone has no argument 'layr' (did you mean 'layer'?)" in say
    assert Path(board).read_bytes() == before


def test_errors_and_advice_name_tools_that_are_listed():
    """An old tool name in an error or a hint is given as family.kind; a value that merely looks like one is not."""
    assert "search.symbols" in app.listed_names("Try search_symbols.") and app.kind_name("add_zone") == "add.zone"
    got = app._advice_named({"fix": "add_zone, then fill", "net": "add_zone", "failed": [{"hint": "use add_via"}]})
    assert got == {"fix": "add.zone, then fill", "net": "add_zone", "failed": [{"hint": "use add.via"}]}


def test_no_description_sends_a_client_to_a_tool_it_cannot_see():
    """Every name of a tool in a listed description is itself listed."""
    tools, word = _tools(), re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
    bad = {(n, w) for n, t in tools.items() for w in word.findall(t.description or "")
           if w in app._ALL and w not in tools}
    assert not bad, sorted(bad)[:10]


def test_a_search_with_no_match_says_what_is_near():
    """[] read as 'KiCad has no such part'; a name one digit off now comes with its neighbours."""
    from kicad_mcp.board import search_footprints
    from kicad_mcp.schematic import search_symbols
    for find, query, want in ((search_symbols, "TPS54331", "TPS5430"), (search_footprints, "LQFP48 7x7", "LQFP-48_7x7mm")):
        try:
            find(query)
        except ValueError as e:
            assert want in str(e)
        else:
            raise AssertionError(f"{query} matched")


def test_a_net_the_board_does_not_have_is_an_error_not_nothing(board):
    """list, delete and modify used to answer 'none' for a misspelt net. KiCad's '/SDA' answers to SDA too."""
    from kicad_mcp import board as B, pcb_extra as X, routing as R
    B.place_footprint(board, "Resistor_SMD:R_0603_1608Metric", "R1", "1k", 110, 110)
    R.assign_net(board, "/SDA", ["R1.1"])
    R.add_track(board, [[110, 115], [120, 115]], net="/SDA")
    assert len(R.list_tracks(board, "SDA")) == len(R.list_tracks(board, "/SDA")) == 1
    for act in (R.list_tracks, R.delete_tracks, X.delete_zones, lambda b, n: X.modify_tracks(b, n, width_mm=0.5)):
        try:
            act(board, "SDAA")
        except ValueError as e:
            assert "no net 'SDAA'" in str(e) and "/SDA" in str(e)
        else:
            raise AssertionError(act)
    assert len(R.list_tracks(board)) == 1 and R.delete_tracks(board, "SDA") == "Deleted 1 tracks/vias"


def test_an_error_a_client_reads_names_a_listed_tool(board):
    """The words of a tool's own error, through the server: what it says to use is something the client can call."""
    say = _refused("place", footprint={"board_path": board, "footprint": "Nope:Missing", "ref": "R1", "value": "x", "x_mm": 1, "y_mm": 1})
    assert "list.footprint_libraries" in say and "list_footprint_libraries" not in say, say

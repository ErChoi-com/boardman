"""Every tool answers an MCP client with one text block: a returned list is one JSON list, a dict
one JSON object, an empty list "[]".

FastMCP sends one text block per item of a returned list, so a client that joins the blocks got
"{...}\\n{...}" (not JSON) from list.footprints, list.nets, search, get.pads ... while other tools
gave one object, and an empty list gave no block at all (practice run01, F18 / F12(1)). Checked
through a real MCP ClientSession talking to the server's own FastMCP instance.
"""
from __future__ import annotations

import asyncio
import json

from plain_answer import plain


def _calls(calls):
    """Run [(tool, args)] through an MCP ClientSession; the answers' content blocks."""
    from mcp.shared.memory import create_connected_server_and_client_session
    from kicad_mcp import mcp

    async def go():
        out = []
        async with create_connected_server_and_client_session(mcp._mcp_server) as s:
            for name, args in calls:
                r = await s.call_tool(name, args)
                assert not r.isError, (name, r.content)
                out.append(r.content)
        return out
    return asyncio.run(go())


def _one_json(blocks):
    assert len(blocks) == 1, f"{len(blocks)} blocks: {[b.text[:60] for b in blocks]}"
    return plain(json.loads(blocks[0].text))


def test_lists_are_one_json_list(board):
    """Fails if a list result is split into one block per item (or no block when empty)."""
    from kicad_mcp.pcb.board import place_footprint
    empty, = _calls([("list", {"footprints": {"board_path": board}})])
    assert _one_json(empty) == []
    for i, x in enumerate((110, 120)):
        place_footprint(board, "Resistor_SMD:R_0805_2012Metric", f"R{i + 1}", "1k", x, 120)
    fps, search, old_name, outline = _calls([
        ("list", {"footprints": {"board_path": board}}),          # a family kind
        ("search", {"symbols": {"query": "USB_C_Receptacle"}}),   # several hits
        ("list_footprints", {"board_path": board}),               # pre-family name, still callable
        ("board_extents", {"board_path": board}),                 # a dict stays one object
    ])
    assert sorted(f["ref"] for f in _one_json(fps)) == ["R1", "R2"]
    hits = _one_json(search)
    assert isinstance(hits, list) and len(hits) > 1
    assert len(_one_json(old_name)) == 2
    assert isinstance(_one_json(outline), dict)

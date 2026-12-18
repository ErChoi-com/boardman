"""Every tool's input schema (as FastMCP builds it, and as a family advertises it per kind) names
only the tool's own named parameters: no argument a client must send that the function then refuses.

Why: edit_zone took `**unexpected` to word its own error for unknown arguments; FastMCP turned it
into a required field named `unexpected`, and pydantic then refused it, so edit.zone could not be
called at all (practice run F22). Any *args / **kwargs on a tool leaks the same way.
"""
from __future__ import annotations

import inspect


def _named_params(fn) -> tuple[set, set]:
    ps = inspect.signature(fn).parameters.values()
    named = {p.name for p in ps if p.kind not in (p.VAR_KEYWORD, p.VAR_POSITIONAL)}
    required = {p.name for p in ps if p.name in named and p.default is p.empty}
    return named, required


def test_every_tool_schema_matches_its_signature(work):
    """Fails naming each tool (or family kind) whose schema has a property that is not a named
    parameter, or a required field that the signature gives a default."""
    import kicad_mcp  # noqa: F401
    from kicad_mcp import app
    from mcp.server.fastmcp.utilities.func_metadata import func_metadata
    bad = []
    families = set(app.FAMILIES)
    for name, (fn, *_rest) in app._ALL.items():
        if name in families:
            continue
        schema = func_metadata(fn).arg_model.model_json_schema()
        named, required = _named_params(fn)
        props, req = set(schema.get("properties", {})), set(schema.get("required", []))
        if props - named or req != required:
            bad.append(f"{app.kind_name(name) or name}: extra {sorted(props - named)}, "
                       f"required {sorted(req)} vs signature {sorted(required)}")
    assert len(app._ALL) > 100, "the scan found too few tools"
    assert not bad, "schemas that don't match their function:\n" + "\n".join(bad)


def test_no_tool_takes_var_arguments(work):
    """A tool with *args or **kwargs gets a schema field it can't accept (the edit_zone bug)."""
    import kicad_mcp  # noqa: F401
    from kicad_mcp import app
    bad = [f"{n}({p.name})" for n, (fn, *_r) in app._ALL.items() if n not in app.FAMILIES
           for p in inspect.signature(fn).parameters.values() if p.kind in (p.VAR_KEYWORD, p.VAR_POSITIONAL)]
    assert not bad, f"tools with *args / **kwargs: {bad}"


def test_edit_zone_list_form_through_the_server(board):
    """edit.zone with only board_path and net, called the way a client calls it, reaches the tool
    (it used to fail validation asking for `unexpected`)."""
    import asyncio
    import pytest
    import kicad_mcp  # noqa: F401
    from kicad_mcp.app import mcp
    from mcp.server.fastmcp.exceptions import ToolError
    with pytest.raises(ToolError, match="No zone matches"):
        asyncio.run(mcp.call_tool("edit", {"zone": {"board_path": board, "net": "GND"}}))

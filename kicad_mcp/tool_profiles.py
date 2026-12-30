"""Meta tools: what tools exist, full help for one, and loading more groups at run time. Always on,
whatever profile KICAD_MCP_TOOLS picks (see app.activate)."""
from __future__ import annotations

import inspect

from mcp.server.fastmcp import Context

from . import answer, app
from .app import mcp


@mcp.tool()
def tool_groups() -> dict:
    """Tool groups {group: {on, n, tools}}; load one with enable_tools."""
    out = {}
    for n, (*_, g) in sorted(app._ALL.items()):
        if g == app.COMPAT:
            continue
        e = out.setdefault(g, {"on": 0, "n": 0, "tools": []})
        e["n"] += 1
        e["on"] += n in app._ACTIVE
        e["tools"].append(n)
    return out


@mcp.tool()
def tool_help(name: str | None = None) -> dict:
    """Full description and arguments of a tool (descriptions are cut short to save tokens). For a
    family: its kinds; 'family.kind' (e.g. 'list.nets') gives that kind's full help. No name: every group and its tools."""
    if name is None:
        return tool_groups()
    fam, _, kind = name.partition(".")
    if kind:
        kinds = app.FAMILIES.get(fam, {}) | app.RETIRED.get(fam, {})
        if kind not in kinds:
            here = sorted(app.FAMILIES.get(fam, {}))
            raise ValueError(f"no kind {kind!r} in {fam!r}; {app.elsewhere([kind], [k for k in here if kind.rstrip('s') in k or k.rstrip('s') in kind])}. Kinds: {here}")
        return {**tool_help(kinds[kind]), "call": f"{fam}({kind}={{...}})"}
    if name not in app._ALL:
        raise ValueError(f"no tool {name!r}")
    if name in app.FAMILIES:
        fn, *_, g = app._ALL[name]
        return {"group": g, "on": name in app._ACTIVE, "doc": inspect.cleandoc(fn.__doc__ or ""),
                "kinds": {k: app.short_doc(app._ALL[m][0].__doc__ or "", app.DESC_MAX_CHARS)
                          for k, m in app.FAMILIES[name].items()}}
    fn, *_, g = app._ALL[name]
    sig = inspect.signature(fn)
    args = {k: (None if p.default is inspect.Parameter.empty else p.default) for k, p in sig.parameters.items()
            if k != "ctx"}
    return {"group": g, "on": name in app._ACTIVE, "doc": inspect.cleandoc(fn.__doc__ or ""),
            "args": {k: repr(v) if v is not None and not isinstance(v, (int, float, str, bool)) else v
                     for k, v in args.items()},
            "required": [k for k, p in sig.parameters.items() if p.default is inspect.Parameter.empty and k != "ctx"],
            **({"now": now} if (now := app.now_names(name)) != name else {})}


@mcp.tool()
def enable_tools(groups: str, ctx: Context | None = None) -> dict:
    """Load more tools: comma list of groups or tool names (see tool_groups). The client is told
    the tool list changed."""
    before = set(app._ACTIVE)
    app._register(app.select(groups))
    added = sorted(app._ACTIVE - before)
    if added and ctx is not None:
        try:
            import asyncio
            asyncio.get_running_loop().create_task(ctx.session.send_tool_list_changed())
        except Exception:  # noqa: BLE001 - no live session (direct call): nothing to notify
            pass
    return {"added": len(added), "active": len(app._ACTIVE)}


@mcp.tool()
def read_answer(id: str, path: str = "", where: dict | None = None, fields: list[str] | None = None, offset: int = 0,
                limit: int = 1000, count_by: str | None = None) -> dict:
    """Read on in an answer that was shortened (its `cut` names the id and the paths). path: a list in it, like
    'nets' or 'nets[3].pads' (for 'nets[*].pads' read nets, or nets[3].pads when even one row is too long); where: {field: value}, {field: [values]} or {field: {'>': 1, '<': 5, 'has': 'usb', 'not':
    'GND'}}, all of them met; fields: only these of each row; offset, limit: the page (fewer rows when they don't fit;
    next_offset goes on); count_by: instead of rows, how many have each value of a field. A map is read as rows with
    a `key`. The last 500 shortened answers are kept, until the server stops."""
    return answer.read(id, path, where, fields, offset, limit, count_by)

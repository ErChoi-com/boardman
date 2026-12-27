"""Meta tools: what tools exist, full help for one, and loading more groups at run time. Always on,
whatever profile KICAD_MCP_TOOLS picks (see app.activate)."""
from __future__ import annotations

import inspect

from mcp.server.fastmcp import Context

from . import app
from .app import mcp


@mcp.tool()
def tool_groups() -> dict:
    """Tool groups {group: {on, n, tools}}; load one with enable_tools."""
    out = {}
    for n, (*_, g) in sorted(app._ALL.items()):
        e = out.setdefault(g, {"on": 0, "n": 0, "tools": []})
        e["n"] += 1
        e["on"] += n in app._ACTIVE
        e["tools"].append(n)
    return out


def _full_doc(fn) -> str:
    """The whole docstring, naming other tools as they are listed."""
    return app.listed_names(inspect.cleandoc(fn.__doc__ or ""))


@mcp.tool()
def tool_help(name: str) -> dict:
    """Full description and arguments of a tool (descriptions are cut short to save tokens). For a
    family: its kinds; 'family.kind' (e.g. 'list.nets') gives that kind's full help."""
    fam, _, kind = name.partition(".")
    if kind:
        if kind not in app.FAMILIES.get(fam, {}):
            raise ValueError(f"no kind {kind!r} in {fam!r}; kinds: {sorted(app.FAMILIES.get(fam, {}))}")
        return {**tool_help(app.FAMILIES[fam][kind]), "call": f"{fam}({kind}={{...}})"}
    if name not in app._ALL:
        raise ValueError(f"no tool {name!r}")
    if name in app.FAMILIES:
        fn, *_, g = app._ALL[name]
        return {"group": g, "on": name in app._ACTIVE, "doc": _full_doc(fn),
                "kinds": {k: app.short_doc(_full_doc(app._ALL[m][0]), app.DESC_MAX_CHARS)
                          for k, m in app.FAMILIES[name].items()}}
    fn, *_, g = app._ALL[name]
    sig = inspect.signature(fn)
    args = {k: (None if p.default is inspect.Parameter.empty else p.default) for k, p in sig.parameters.items()
            if k != "ctx"}
    return {"group": g, "on": name in app._ACTIVE, "doc": _full_doc(fn),
            "args": {k: repr(v) if v is not None and not isinstance(v, (int, float, str, bool)) else v
                     for k, v in args.items()},
            "required": [k for k, p in sig.parameters.items() if p.default is inspect.Parameter.empty and k != "ctx"],
            **({"now": f"{app.family_of(name)}({name[len(app.family_of(name)) + 1:]}={{...}})"}
               if app.family_of(name) else {})}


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

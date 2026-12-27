"""Every module in kicad_mcp/ that defines an @mcp.tool() is imported by kicad_mcp/__init__.py, and
every tool it defines is registered on the server under its own name.

Why: four modules (about 70 tools) once sat in the package unimported, so the server never
offered them, and nothing failed. A module added later, or an import dropped from the long
`from . import ...` line, must fail here instead.
"""
from __future__ import annotations

import ast
import asyncio
from pathlib import Path

PKG = Path(__file__).resolve().parents[1] / "kicad_mcp"


def _is_tool(dec) -> bool:
    """@mcp.tool() or @mcp.tool (with or without arguments)."""
    f = dec.func if isinstance(dec, ast.Call) else dec
    return isinstance(f, ast.Attribute) and f.attr == "tool" and isinstance(f.value, ast.Name) and f.value.id == "mcp"


def _tool_defs(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(_is_tool(d) for d in node.decorator_list):
            name = node.name
            for d in node.decorator_list:  # @mcp.tool(name="x") registers as x
                if isinstance(d, ast.Call) and _is_tool(d):
                    for kw in d.keywords:
                        if kw.arg == "name" and isinstance(kw.value, ast.Constant):
                            name = kw.value.value
            out.append(name)
    return out


def _imported_by_init() -> set[str]:
    tree = ast.parse((PKG / "__init__.py").read_text(encoding="utf-8"))
    return {".".join([*(node.module.split(".") if node.module else []), a.name])
            for node in tree.body if isinstance(node, ast.ImportFrom) and node.level == 1 for a in node.names}


def _tool_modules() -> dict[str, list[str]]:
    """{"pcb.board": its tools, ...} for every module but the vendored and archived ones."""
    return {".".join(p.relative_to(PKG).with_suffix("").parts): t for p in sorted(PKG.rglob("*.py"))
            if not p.relative_to(PKG).parts[0].startswith(("_", "legacy")) and (t := _tool_defs(p))}


def test_every_tool_module_is_imported_by_init(work):
    """Fails naming any module with tools that __init__ doesn't import."""
    mods = _tool_modules()
    assert len(mods) > 10, f"found only {sorted(mods)}: the scan is broken"
    missing = sorted(set(mods) - _imported_by_init())
    assert not missing, f"modules define @mcp.tool but kicad_mcp/__init__.py doesn't import them: {missing}"


def test_every_defined_tool_is_registered_once(work):
    """Fails naming any tool that is defined but not on the server, or defined twice (the later
    definition silently replaces the earlier one)."""
    import kicad_mcp  # noqa: F401
    from kicad_mcp.app import mcp
    registered = {t.name for t in asyncio.run(mcp.list_tools())}
    where: dict[str, list[str]] = {}
    for mod, tools in _tool_modules().items():
        for t in tools:
            where.setdefault(t, []).append(mod)
    dup = {t: m for t, m in where.items() if len(m) > 1}
    assert not dup, f"tool names defined in more than one place: {dup}"
    from kicad_mcp import app
    reachable = registered | {m for kinds in app.FAMILIES.values() for m in kinds.values() if m in app._ALL}
    reachable |= {m for kinds in app.RETIRED.values() for m in kinds.values()} | set(app.REPLACED)   # they answer, unlisted
    absent = sorted(f"{m[0]}.{t}" for t, m in where.items() if t not in reachable)
    assert not absent, f"defined but not registered: {absent}"


def test_scan_catches_an_unimported_module(work):
    """The check must fail for the mistake it exists for: drop a module from the import list."""
    mods = _tool_modules()
    imported = _imported_by_init() - {"design.checkpoints"}
    assert "design.checkpoints" in set(mods) - imported, "removing an import is not detected"

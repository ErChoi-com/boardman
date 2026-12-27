"""The tool list sent to clients stays small without losing anything: profiles pick whole groups,
slimmed schemas keep every argument and type, cut descriptions are whole sentences of the full one,
and the full text is always one tool_help call away.

300+ tools cost ~64k tokens per conversation before slimming; a design agent should pay a few
thousand. The mistakes worth catching: the budget creeping back up, a new module whose tools land
in no group, schema slimming dropping an argument or a type, or a description cut mid-word.
"""
from __future__ import annotations

import asyncio
import json

from quality import properties as P

import kicad_mcp  # noqa: F401  (registers and activates every tool)
from kicad_mcp import app
from kicad_mcp.app import mcp

DESIGN_TOKEN_BUDGET = 6000   # profile "design": ~4.6k today
ALL_TOKEN_BUDGET = 40000     # everything: ~33k today (64k before slimming)
CHARS_PER_TOKEN = 4


def _tools():
    return {t.name: t for t in asyncio.run(mcp.list_tools())}


def _tokens(names, tools):
    """What a profile sends: each plain tool, and each family with only the kinds the profile names."""
    kinds, plain = {}, []
    for n in names:
        fam, _, kind = n.partition(".")
        if fam in app.FAMILIES:
            kinds.setdefault(fam, set()).update([kind] if kind else app.FAMILIES[fam])
        else:
            plain.append(n)
    chars = sum(len(tools[n].description or "") + len(json.dumps(tools[n].inputSchema)) for n in plain)
    chars += sum(len(tools[f].description or "") + len(json.dumps(app.family_schema(f, ks))) for f, ks in kinds.items())
    return chars // CHARS_PER_TOKEN


def test_token_budgets():
    """Catches: descriptions or schemas growing back (a docstring pasted whole, slimming off)."""
    tools = _tools()
    assert set(tools) == set(app.select("all")), "default profile must be every tool but the old family members"
    d, a = _tokens(app.select("design"), tools), _tokens(tools, tools)
    assert d <= DESIGN_TOKEN_BUDGET, f"design profile {d} tokens > {DESIGN_TOKEN_BUDGET}"
    assert a <= ALL_TOKEN_BUDGET, f"all tools {a} tokens > {ALL_TOKEN_BUDGET}"
    assert "design_from_netlist" in app.select("design") and "tool_help" in app.select("core")


def test_every_tool_in_a_group():
    """Catches: a new module missing from GROUP_OF_MODULE (its tools would only load with 'all')."""
    misc = sorted(n for n, v in app._ALL.items() if v[3] == "misc")
    assert not misc, f"tools in no group (add their module to app.GROUP_OF_MODULE): {misc}"
    groups = {v[3] for v in app._ALL.values()} - {app.COMPAT}
    covered = set().union(*(app.select(g) for g in groups))
    assert covered == {n for n, v in app._ALL.items() if v[3] != app.COMPAT}


def _gen_tool(rng):
    return {"name": rng.choice(sorted(app._ACTIVE - set(app.FAMILIES)))}   # families: test_families


def test_slim_schema_keeps_every_argument():
    """Catches: slimming that drops a property, a required flag, or a type (Optional[X] must stay X)."""
    tools = _tools()

    def holds(case, _):
        t = mcp._tool_manager.get_tool(case["name"])
        full = t.fn_metadata.arg_model.model_json_schema()
        slim = tools[case["name"]].inputSchema
        assert set(slim.get("properties", {})) == set(full.get("properties", {})), case
        assert sorted(slim.get("required", [])) == sorted(full.get("required", [])), case
        for k, fp in full.get("properties", {}).items():
            sp = slim["properties"][k]
            types = {a.get("type") for a in fp.get("anyOf", [fp])} - {"null"}
            if len(types) == 1 and None not in types:
                assert sp.get("type") == types.pop() or "anyOf" in sp, f"{case['name']}.{k}: {fp} -> {sp}"
        assert '"title"' not in json.dumps({k: v for k, v in slim.items() if k != "properties"})
        return True

    P.postcondition(lambda c: None, _gen_tool, holds, seeds=range(60))


def test_short_docs_are_sentences_of_the_full_doc():
    """Catches: a cut mid-word without the marker, a cut doc that isn't the full doc's start, or
    tool_help not returning the full text."""
    tools = _tools()

    def holds(case, _):
        n = case["name"]
        full = app.listed_names(" ".join((app._ALL[n][0].__doc__ or "").split()))
        short = tools[n].description
        h = " ".join(app._ALL[n] and kicad_mcp.tool_profiles.tool_help(n)["doc"].split())
        assert h == full, f"tool_help({n}) is not the full doc"
        if short.endswith(app.MORE):
            body = short[: -len(app.MORE)].removesuffix("...")
            assert full.startswith(body), f"{n}: short doc is not the start of the full doc"
            lim = app.DESC_CORE_MAX_CHARS if app._ALL[n][3] == "core" else app.DESC_MAX_CHARS
            assert len(body) <= lim + 1, f"{n}: {len(body)} > {lim}"
        else:
            assert short == full, f"{n}: changed without the cut marker"
        return True

    P.postcondition(lambda c: None, _gen_tool, holds, seeds=range(80))


def test_bad_profile_refused_and_slim_tools_still_run():
    """Catches: a typo'd profile silently loading nothing; an omitted Optional argument rejected
    because slimming changed what the server validates."""
    for bad in ["desgn", "pcb,nope", "all,xyz_tool"]:
        try:
            app.select(bad)
        except ValueError as e:
            assert bad.split(",")[-1] in str(e) or "desgn" in str(e)
        else:
            raise AssertionError(f"profile {bad!r} accepted")
    out = asyncio.run(mcp.call_tool("calc", {"wavelength": {"freq_hz": 1e9}}))
    assert out, out
    r = kicad_mcp.tool_profiles.enable_tools("calc")
    assert r["active"] == len(app._ACTIVE) and r["added"] == 0

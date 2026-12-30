"""A family tool does exactly what its member tools did: family(kind={args}) returns what the member
returns for the same args, fails with the member's own error, and advertises the member's own schema.

Families fold ~300 tools into a few dozen so a client's tool list stays small. The mistakes worth
catching: a kind whose schema drifted from its member (an argument dropped, a required flag lost),
dispatch reaching the wrong member, a bad call answered instead of refused (no kind, two kinds, an
unknown kind), and the old names leaking back into the default list or disappearing entirely.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
from pathlib import Path

import pytest
from quality import properties as P

import kicad_mcp  # noqa: F401  (registers and activates every tool)
from kicad_mcp import app
from kicad_mcp.app import mcp

ALLOWED = (ValueError, KeyError, TypeError, FileNotFoundError, ZeroDivisionError)
MEMBERS = sorted((f, k) for f, kinds in app.FAMILIES.items() for k in kinds)
NUM_RANGE = (0.01, 100.0)


def _value(rng, schema):
    """A plausible value for one schema property (numbers in NUM_RANGE, enums from the enum)."""
    alts = [a for a in schema.get("anyOf", [schema]) if a.get("type") != "null"] or [schema]
    s = rng.choice(alts)
    if "enum" in s:
        return rng.choice(s["enum"])
    t = s.get("type")
    if t == "number":
        return round(rng.uniform(*NUM_RANGE), 3)
    if t == "integer":
        return rng.randint(1, int(NUM_RANGE[1]))
    if t == "boolean":
        return rng.random() < 0.5
    if t == "string":
        return rng.choice(["", "x", "external", "pi", "E24"])
    return None


def _gen_call(rng):
    """A member and arguments for it: every required argument, a random subset of the optional ones."""
    fam, kind = rng.choice(MEMBERS)
    schema = app._member_meta(app.FAMILIES[fam][kind]).arg_model.model_json_schema()
    req = set(schema.get("required", []))
    args = {}
    for name, ps in schema.get("properties", {}).items():
        if name in req or rng.random() < 0.3:
            v = _value(rng, ps)
            if v is not None or name not in req:
                args[name] = v
    return {"family": fam, "kind": kind, "args": args}


def _outcome(fn):
    """fn's answer or error type, run in a fresh empty folder (the same path every time), so a call
    that writes files (create.project) meets the same state on the member's side and the family's."""
    here, box = os.getcwd(), Path("call").resolve()
    shutil.rmtree(box, ignore_errors=True)
    box.mkdir()
    os.chdir(box)
    try:
        return _answer(fn)
    finally:
        os.chdir(here)


def _answer(fn):
    try:
        return ("ok", json.dumps(fn(), sort_keys=True, default=str))
    except ALLOWED as e:
        return ("error", type(e).__name__)
    except Exception as e:  # pydantic's ValidationError: same model on both sides, same verdict
        return ("error", type(e).__name__)


def test_family_call_matches_member_call():
    """Catches: dispatch to the wrong member, arguments lost or renamed on the way, or a family
    answering where the member refuses (or the reverse)."""
    def ref(c):
        member = app.FAMILIES[c["family"]][c["kind"]]
        return _outcome(lambda: app._ALL[member][0](**app._member_args(member, c["args"])))

    def fam(c):
        return _outcome(lambda: app.call_family(c["family"], **{c["kind"]: c["args"]}))

    P.matches_reference(fam, ref, _gen_call, seeds=range(80))


def _read_signature(text: str) -> dict:
    """{argument: (required, its type and default as written)} of a listed signature, split at the commas between arguments."""
    out, depth, part, quoted = {}, 0, "", False
    for ch in text + ",":
        quoted ^= ch == '"' and not part.endswith("\\")
        depth += 0 if quoted else (ch in "[{") - (ch in "]}")
        if ch == "," and not depth and not quoted:
            m = re.fullmatch(r"\s*(\w+)(\??): (.*)", part, re.S)
            if m:
                out[m[1]] = (not m[2] and " = " not in m[3], m[3])
            part = ""
        else:
            part += ch
    return out


def test_what_is_listed_of_a_kind_is_the_members_own_arguments():
    """Catches: a kind listed with fewer arguments, a required one that reads as optional, another type or default, or a kind
    paired with the wrong member (each kind is named inside its member's name, checked independently of the pairing table)."""
    tools = {t.name: t for t in asyncio.run(mcp.list_tools())}
    for fam, kinds in app.FAMILIES.items():
        props = tools[fam].inputSchema["properties"]
        assert set(props) == set(kinds), fam
        for kind, member in kinds.items():
            assert kind in member, f"{fam}.{kind} -> {member}: kind is not the member's own name"
            want = app.slim_schema(app._member_meta(member).arg_model.model_json_schema())
            assert app.family_schema(fam, [kind])["properties"][kind] == want           # KICAD_MCP_SCHEMAS=full lists this
            text = props[kind].get("description", "").removesuffix(". " + app.HINTS.get(f"{fam}.{kind}", "\0"))
            got = _read_signature(text)
            assert set(got) == set(want.get("properties", {})), f"{fam}.{kind}: {text}"
            for name, p in want.get("properties", {}).items():
                required, rest = got[name]
                assert required == (name in want.get("required", [])), f"{fam}.{kind}.{name}: {text}"
                if "default" in p:
                    assert json.loads(rest.split(" = ", 1)[1]) == p["default"], f"{fam}.{kind}.{name}: {text}"
                word = {"array": "[", "object": ("{", "object")}.get(p.get("type"), p.get("type") or "")
                assert rest.startswith(word) or "enum" in p, f"{fam}.{kind}.{name}: {rest} for {p}"
    unknown = [h for h in app.HINTS if h.split(".", 1)[1] not in app.FAMILIES.get(h.split(".")[0], {})]
    assert not unknown, f"hints for kinds that don't exist: {unknown}"


def test_bad_family_calls_refused():
    """Catches: no kind, an empty list, or an unknown kind (alone or beside a known one) answered instead of refused with the choices."""
    fam, kinds = next(iter(app.FAMILIES.items()))
    a, b = sorted(kinds)[:2]
    for kw in ({}, {a: []}, {b: {}, "no_such_kind": {}}, {"no_such_kind": {}}):
        try:
            app.call_family(fam, **kw)
        except ValueError as e:
            assert a in str(e), e
        else:
            raise AssertionError(f"{fam}({kw}) accepted")


def test_every_kind_answers_to_its_name_through_the_server():
    """Catches: connect(name=...), whose keyword was taken for a parameter of the call's own; no kind may be listed and not run."""
    missed = {}
    for fam, kinds in app.FAMILIES.items():
        for kind, member in kinds.items():
            with pytest.raises(Exception) as e:
                asyncio.run(app.mcp.call_tool(fam, {kind: {"no_such_argument": 1}}))
            if f"{app.kind_name(member) or member} takes no 'no_such_argument'" not in str(e.value):
                missed[f"{fam}.{kind}"] = str(e.value)[:200]
    assert not missed, missed



def test_old_names_hidden_by_default_but_reachable():
    """Catches: members still in the default tool list (no saving), gone for a profile naming them,
    or an old name no longer answering calls (breaking scripts written before families)."""
    listed = {t.name for t in asyncio.run(mcp.list_tools())}
    members = {m for kinds in app.FAMILIES.values() for m in kinds.values()}
    assert not members & listed, sorted(members & listed)[:5]
    assert set(app.FAMILIES) <= listed
    m = sorted(members)[0]
    assert m in app.select(m)
    old = asyncio.run(mcp.call_tool("calc_wavelength", {"freq_hz": 1e9}))
    text = old[0][0].text if isinstance(old, tuple) else old[0].text
    assert json.loads(text) == json.loads(json.dumps(app.call_family("calc", wavelength={"freq_hz": 1e9})))
    assert "calc_wavelength" not in {t.name for t in asyncio.run(mcp.list_tools())}, "old name listed after a call"


def test_family_over_mcp_matches_direct():
    """Catches: the MCP path (schema swap, dispatch hook) diverging from a direct call."""
    out = asyncio.run(mcp.call_tool("calc", {"wavelength": {"freq_hz": 1e9}}))
    direct = app.call_family("calc", wavelength={"freq_hz": 1e9})
    text = out[0][0].text if isinstance(out, tuple) else out[0].text
    assert json.loads(text) == json.loads(json.dumps(direct)), (text, direct)


def test_family_examples_are_real_calls():
    """Catches: an instruction whose example names a kind the family lacks or an argument the kind
    does not take (every agent reading it would copy the mistake)."""
    import ast
    import re
    for fam in app.FAMILIES:
        doc = app._ALL[fam][0].__doc__
        m = re.search(rf"Example: {fam}\((\w+)=(\{{.*?\}})\)", doc, re.S)
        assert m, f"{fam}: no 'Example: {fam}(kind={{...}})' in its instructions"
        kind, args = m.group(1), ast.literal_eval(m.group(2))
        assert kind in app.FAMILIES[fam], f"{fam}: example kind {kind!r} is not one of its kinds"
        props = app._member_meta(app.FAMILIES[fam][kind]).arg_model.model_json_schema().get("properties", {})
        wrong = sorted(set(args) - set(props))
        assert not wrong, f"{fam}({kind}=...): no arguments {wrong}; it takes {sorted(props)}"


def test_profile_naming_a_kind_advertises_only_that_kind():
    """Catches: a profile asking for add.zone getting all 38 add kinds (the design profile's budget
    tripled this way), or enable_tools('add.symbol') not adding the kind to the live schema."""
    import os
    import subprocess
    import sys
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    # KiCad's Windows Python ignores PYTHONPATH, so the child puts the repository on sys.path itself
    code = (f"import sys; sys.path.insert(0, {root!r})\n"
            "import asyncio, json, kicad_mcp\n"
            "from kicad_mcp.app import mcp\n"
            "from kicad_mcp import tool_profiles\n"
            "kinds = lambda: sorted({t.name: t for t in asyncio.run(mcp.list_tools())}['add'].inputSchema['properties'])\n"
            "a = kinds(); tool_profiles.enable_tools('add.symbol'); print(json.dumps([a, kinds()]))\n")
    env = {**os.environ, "KICAD_MCP_TOOLS": "add.zone"}
    out = subprocess.run([sys.executable, "-c", code], stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    before, after = json.loads(out.stdout.strip().splitlines()[-1])
    assert before == ["zone"], before
    assert after == ["symbol", "zone"], after


def test_every_design_profile_tool_is_a_real_tool():
    """The design profile is the tools a netlist-first agent needs from request to order package
    (cost included); each name in it is a registered tool. Catches: a renamed or misspelt tool
    dropped from the profile without a word (the profile keeps only names it finds)."""
    assert app.DESIGN_TOOLS <= set(app._ALL), sorted(app.DESIGN_TOOLS - set(app._ALL))
    assert {"estimate_cost", "lookup_price", "record_price", "check_board", "fab_package"} <= app.DESIGN_TOOLS

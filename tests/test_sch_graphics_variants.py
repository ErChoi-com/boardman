"""Schematic graphics, assembly variants, pin types, library refresh and bulk field edits each do
exactly what they say to the .kicad_sch text and nothing else, and the file still loads in
kicad-cli afterwards.

These tools edit S-expressions by splicing text. The risks are the usual ones for that: an edit
that lands in lib_symbols instead of the sheet, a variant written into the wrong instance path,
a bulk edit that touches symbols the selector did not pick, and a file KiCad no longer opens.
Assembly variants use KiCad 10's own per-instance (variant ...) blocks, so kicad-cli's BOM with
--variant is the reference for what a variant means.
"""
from __future__ import annotations

import csv
import re
import subprocess
from pathlib import Path

from quality import properties as P

import kicad_mcp  # noqa: F401  (registers every tool)
from kicad_mcp.sch import schematic as SC
from kicad_mcp.sch import sch_graphics_variants as M
from kicad_mcp.app import KICAD_CLI

ALLOWED = (ValueError, KeyError, FileNotFoundError)
KINDS = ["rectangle", "circle", "arc", "polyline"]


def _cli(*args):
    r = subprocess.run([str(KICAD_CLI), *args], capture_output=True, text=True, timeout=120,
                       stdin=subprocess.DEVNULL)
    assert r.returncode == 0, f"kicad-cli {args[:3]} failed: {r.stdout}{r.stderr}"
    return r.stdout + r.stderr


def _loads(sch: str):
    """kicad-cli reads the file (a netlist export fails on a file it cannot parse)."""
    out = Path(sch).with_suffix(".net")
    _cli("sch", "export", "netlist", "-o", str(out), sch)
    assert out.exists()


def _bom(sch: str, variant: str | None = None) -> dict:
    out = Path(sch).parent / "bom_check.csv"
    args = ["sch", "export", "bom", "--fields", "Reference,Value,MPN,DNP", "--group-by", "", "-o", str(out)]
    if variant:
        args += ["--variant", variant]
    _cli(*args, sch)
    with open(out, encoding="utf-8", newline="") as f:
        return {r["Reference"]: r for r in csv.DictReader(f)}


def _parts(sch: str, n: int = 4) -> list[str]:
    refs = []
    for i in range(n):
        lib = ["Device:R", "Device:C", "Device:LED"][i % 3]
        refs.append(SC.add_symbol(sch, lib, 50.8 + 12.7 * i, 50.8, value=f"V{i}")["ref"])
    return refs


# ----------------------------------------------------------------------------- graphics
def _gen_shape(rng):
    kind = rng.choice(KINDS)
    c = lambda: round(rng.uniform(-50, 300), 2)
    common = {"stroke_width_mm": rng.choice([0, 0.1, 0.254, 1]),
              "stroke_type": rng.choice(["default", "solid", "dash", "dot", "dash_dot", "dash_dot_dot"]),
              "fill": rng.choice(["none", "outline", "background", "color"])}
    if common["fill"] == "color":
        common["fill_color"] = [rng.randint(0, 255), rng.randint(0, 255), rng.randint(0, 255), 0.5]
    if rng.random() < 0.3:
        common["stroke_color"] = [255, 0, 0, 1]
    if kind == "rectangle":
        geo = {"start_mm": [c(), c()], "end_mm": [c(), c()]}
        if geo["start_mm"] == geo["end_mm"]:
            return P.SKIP
    elif kind == "circle":
        geo = {"center_mm": [c(), c()], "radius_mm": round(rng.uniform(0.1, 40), 2)}
    elif kind == "arc":
        cx, cy, r = c(), c(), rng.uniform(1, 30)
        import math
        a0 = rng.uniform(0, 360)
        sweep = rng.uniform(20, 300)
        pt = lambda a: [round(cx + r * math.cos(math.radians(a)), 3), round(cy + r * math.sin(math.radians(a)), 3)]
        geo = {"start_mm": pt(a0), "mid_mm": pt(a0 + sweep / 2), "end_mm": pt(a0 + sweep)}
    else:
        geo = {"points_mm": [[c(), c()] for _ in range(rng.randint(2, 8))], "closed": rng.random() < 0.3}
    return {"kind": kind, **geo, **common}


def _add(sch, case):
    args = {k: v for k, v in case.items() if k != "kind"}
    return getattr(M, f"add_schematic_{case['kind']}")(sch, **args)


def test_graphics_round_trip(project):
    """What add_* writes, list_schematic_graphics reads back (kind, geometry, style)."""
    sch = project["schematic"]

    def enc(case):
        return _add(sch, case)["uuid"]

    def dec(uid):
        g = next(g for g in M.list_schematic_graphics(sch) if g["uuid"] == uid)
        return {k: v for k, v in g.items() if k != "uuid"}

    def eq(back, case):
        want = dict(case)
        if want["kind"] == "polyline" and want.get("closed"):
            want["points_mm"] = want["points_mm"] + [want["points_mm"][0]]
        want.pop("closed", None)
        want.setdefault("stroke_color", None)
        want.setdefault("fill_color", None)
        back = dict(back)
        for k in list(want):
            if k.endswith("_mm") and want[k] is not None:
                a, b = back.get(k), want[k]
                if isinstance(b, list) and b and isinstance(b[0], list):
                    if [[round(x, 3) for x in p] for p in a] != [[round(x, 3) for x in p] for p in b]:
                        return False
                elif isinstance(b, list):
                    if [round(x, 3) for x in a] != [round(x, 3) for x in b]:
                        return False
                elif round(a, 3) != round(b, 3):
                    return False
            elif back.get(k) != want[k]:
                return False
        return True

    P.round_trip(enc, dec, _gen_shape, eq=eq, seeds=range(40))
    _loads(sch)


def test_graphics_delete_undoes_add(project):
    """Adding a shape and deleting it by uuid leaves the file byte-for-byte as it was."""
    sch = project["schematic"]
    _parts(sch, 2)
    _add(sch, {"kind": "circle", "center_mm": [10, 10], "radius_mm": 3})

    def do(state, case):
        return _add(sch, case)["uuid"]

    def undo(state, uid):
        out = M.delete_schematic_graphics(sch, uuids=[uid])
        assert out["deleted"] == 1, out

    P.undoes(do, undo, lambda rng: (None, _gen_shape(rng)), snapshot=lambda _: Path(sch).read_text(encoding="utf-8"),
             seeds=range(25), min_cases=10)
    assert len(M.list_schematic_graphics(sch)) == 1, "the pre-existing circle must survive"
    _loads(sch)


def test_graphics_refuse_hostile_input(project):
    sch = project["schematic"]
    bad = [
        {"kind": "rectangle", "start_mm": [0, 0], "end_mm": [0, 0]},
        {"kind": "rectangle", "start_mm": [float("nan"), 0], "end_mm": [1, 1]},
        {"kind": "rectangle", "start_mm": [0], "end_mm": [1, 1]},
        {"kind": "rectangle", "start_mm": "x", "end_mm": [1, 1]},
        {"kind": "rectangle", "start_mm": [0, 0], "end_mm": [1e9, 1]},
        {"kind": "circle", "center_mm": [0, 0], "radius_mm": 0},
        {"kind": "circle", "center_mm": [0, 0], "radius_mm": -3},
        {"kind": "circle", "center_mm": [0, 0], "radius_mm": float("inf")},
        {"kind": "arc", "start_mm": [0, 0], "mid_mm": [1, 1], "end_mm": [2, 2]},
        {"kind": "arc", "start_mm": [0, 0], "mid_mm": [0, 0], "end_mm": [0, 0]},
        {"kind": "polyline", "points_mm": []},
        {"kind": "polyline", "points_mm": [[0, 0]]},
        {"kind": "polyline", "points_mm": [[0, 0], None]},
        {"kind": "polyline", "points_mm": [[0, 0], [1, 1]] * 3000},
        {"kind": "circle", "center_mm": [0, 0], "radius_mm": 1, "stroke_type": "wavy"},
        {"kind": "circle", "center_mm": [0, 0], "radius_mm": 1, "fill": "plaid"},
        {"kind": "circle", "center_mm": [0, 0], "radius_mm": 1, "fill": "color"},
        {"kind": "circle", "center_mm": [0, 0], "radius_mm": 1, "stroke_color": [300, 0, 0, 1]},
        {"kind": "circle", "center_mm": [0, 0], "radius_mm": 1, "stroke_width_mm": -1},
        {"kind": "delete"}, {"kind": "delete", "uuids": ["nope"]}, {"kind": "delete", "uuids": "abc"},
        {"kind": "delete", "graphic_kind": "wire"}, {"kind": "list", "graphic_kind": "hexagon"},
    ]
    before = Path(sch).read_text(encoding="utf-8")

    def f(case):
        case = dict(case)
        if case["kind"] == "delete":
            case.pop("kind")
            if "graphic_kind" in case:
                case["kind"] = case.pop("graphic_kind")
            return M.delete_schematic_graphics(sch, **case)
        if case["kind"] == "list":
            return M.list_schematic_graphics(sch, kind=case["graphic_kind"])
        return _add(sch, case)

    P.never_crashes(f, lambda rng: rng.choice(bad), allowed=ALLOWED, seeds=range(80))
    assert Path(sch).read_text(encoding="utf-8") == before, "a refused call must not change the file"
    P.never_crashes(lambda p: M.list_schematic_graphics(p), lambda rng: rng.choice(["", "nope.kicad_sch", str(Path(sch).parent)]),
                    allowed=ALLOWED + (PermissionError, IsADirectoryError), seeds=range(5))


# ----------------------------------------------------------------------------- variants
def _gen_variant_ops(rng):
    ops = []
    for _ in range(rng.randint(1, 8)):
        ops.append((rng.choice(["Lite", "Pro", "Proto"]), rng.sample(range(4), rng.randint(1, 3)), rng.random() < 0.6))
    return ops


def test_variant_bom_matches_model(project):
    """After any sequence of set_variant_dnp calls, kicad-cli's BOM for each variant marks DNP on
    exactly the parts the last call for that (variant, part) said, and the default BOM none."""
    sch = project["schematic"]
    refs = _parts(sch, 4)

    def run(ops):
        model: dict = {}
        for v, idx, dnp in ops:
            M.set_variant_dnp(sch, v, [refs[i] for i in idx], dnp=dnp)
            for i in idx:
                model[(v, refs[i])] = dnp
        got = {}
        for v in {o[0] for o in ops}:
            bom = _bom(sch, v)
            got[v] = sorted(r for r in refs if bom[r]["DNP"])
        assert not any(r["DNP"] for r in _bom(sch).values()), "the default variant must stay populated"
        names = {x["name"] for x in M.list_variants(sch)["variants"]}
        assert {o[0] for o in ops} <= names, names
        return got

    def reference(ops):
        model: dict = {}
        for v, idx, dnp in ops:
            for i in idx:
                model[(v, refs[i])] = dnp
        return {v: sorted(r for r in refs if model.get((v, r))) for v in {o[0] for o in ops}}

    def fresh(ops):
        for v in M.list_variants(sch)["variants"]:
            M.delete_variant(sch, v["name"])
        return ops

    P.matches_reference(lambda ops: run(fresh(ops)), reference, _gen_variant_ops, seeds=range(5))


def test_variant_fields_and_export(project):
    """A variant field override shows in that variant's BOM only; export_variant_bom with
    exclude_dnp drops the variant's DNP parts and keeps the rest."""
    sch = project["schematic"]
    refs = _parts(sch, 3)
    M.create_variant(sch, "Lite", "cheap build")
    M.set_variant_symbol(sch, "Lite", [refs[0]], fields={"Value": "OVR"})
    M.set_variant_dnp(sch, "Lite", [refs[1]])
    assert _bom(sch, "Lite")[refs[0]]["Value"] == "OVR"
    assert _bom(sch)[refs[0]]["Value"] == "V0"
    out = M.export_variant_bom(sch, "Lite", exclude_dnp=True)
    got = {r for row in out["rows"] for r in re.split(r"[,\s]+", row["Refs"]) if r}
    assert got == {refs[0], refs[2]}, out
    lst = {v["name"]: v for v in M.list_variants(sch)["variants"]}
    assert lst["Lite"]["description"] == "cheap build"
    assert lst["Lite"]["dnp"] == [refs[1]]
    assert lst["Lite"]["overrides"][refs[0]]["fields"] == {"Value": "OVR"}
    M.delete_variant(sch, "Lite")
    assert "(variant" not in Path(sch).read_text(encoding="utf-8")
    assert M.list_variants(sch)["variants"] == []
    _cli("sch", "erc", "-o", str(Path(sch).with_suffix(".erc.rpt")), sch)


def test_variant_set_is_idempotent(project):
    """Setting the same variant state twice writes the same file as setting it once."""
    sch = project["schematic"]
    refs = _parts(sch, 4)
    snap = lambda _: Path(sch).read_text(encoding="utf-8")

    def gen(rng):
        return {"variant": rng.choice(["A", "B"]), "refs": rng.sample(refs, rng.randint(1, 4)),
                "dnp": rng.choice([True, False, None]), "in_bom": rng.choice([True, False, None]),
                "fields": rng.choice([None, {"Value": "x"}, {"MPN": "abc", "Value": None}])}

    def gen_some(rng):
        c = gen(rng)
        return P.SKIP if c["dnp"] is c["in_bom"] is c["fields"] is None else c      # nothing to set is refused

    P.idempotent_in_place(lambda c: M.set_variant_symbol(sch, **c), gen_some, observe=lambda c: snap(c), same_result=False,
                          seeds=range(20))
    _loads(sch)


def test_variants_refuse_hostile_input(project):
    sch = project["schematic"]
    refs = _parts(sch, 2)
    bad = [("dnp", "", refs), ("dnp", "Default", refs), ("dnp", "default", refs), ("dnp", "Lite", []),
           ("dnp", "Lite", ["R999"]), ("dnp", "Lite", "R1"), ("dnp", "a\nb", refs), ("dnp", "x" * 200, refs),
           ("sym", "Lite", refs), ("field", "Lite", refs), ("delete", "Nope", None), ("create", "", None),
           ("create", "Default", None), ("bom", "Nope", None)]

    def f(case):
        op, v, r = case
        if op == "dnp":
            return M.set_variant_dnp(sch, v, r)
        if op == "sym":
            return M.set_variant_symbol(sch, v, r)  # nothing to set
        if op == "field":
            return M.set_variant_symbol(sch, v, r, fields={"": "x"})
        if op == "delete":
            return M.delete_variant(sch, v)
        if op == "create":
            return M.create_variant(sch, v)
        return M.export_variant_bom(sch, v)

    before = Path(sch).read_text(encoding="utf-8")
    P.never_crashes(f, lambda rng: rng.choice(bad), allowed=ALLOWED, seeds=range(50))
    assert Path(sch).read_text(encoding="utf-8") == before


# ----------------------------------------------------------------------------- pin type + library refresh
PIN_TYPES = ["input", "output", "bidirectional", "tri_state", "passive", "free", "unspecified", "power_in",
             "power_out", "open_collector", "open_emitter", "no_connect"]


def test_pin_type_round_trip_and_library_refresh_undoes_it(project):
    """set_symbol_pin_type changes what get_symbol_pins reports for that pin only, on every symbol
    sharing the lib_id; update_symbol_from_library puts the library's types back."""
    sch = project["schematic"]
    r1 = SC.add_symbol(sch, "Device:R", 50.8, 50.8)["ref"]
    r2 = SC.add_symbol(sch, "Device:R", 76.2, 50.8)["ref"]
    orig = {p["pin"]: p["type"] for p in SC.get_symbol_pins(sch, r1)}

    def enc(case):
        M.set_symbol_pin_type(sch, case["symbol"], case["pin"], case["type"])
        return case

    def dec(case):
        a = {p["pin"].split(".")[1]: p["type"] for p in SC.get_symbol_pins(sch, r1)}
        b = {p["pin"].split(".")[1]: p["type"] for p in SC.get_symbol_pins(sch, r2)}
        assert a == b, "both R symbols share one embedded lib symbol"
        return {"symbol": case["symbol"], "pin": case["pin"], "type": a[case["pin"]]}

    gen = lambda rng: {"symbol": rng.choice([r1, r2, "Device:R"]), "pin": rng.choice(["1", "2"]),
                       "type": rng.choice(PIN_TYPES)}
    P.round_trip(enc, dec, gen, seeds=range(20))
    M.set_symbol_pin_type(sch, r1, "1", "power_out")
    _loads(sch)
    P.idempotent_in_place(lambda _: M.update_symbol_from_library(sch, "Device:R"), lambda rng: 0,
                          observe=lambda _: Path(sch).read_text(encoding="utf-8"), same_result=False, seeds=range(1))
    assert {p["pin"]: p["type"] for p in SC.get_symbol_pins(sch, r1)} == orig
    _loads(sch)


def test_a_library_symbol_with_its_pins_elsewhere_is_left_and_named(project):
    """A maker's FT230XQ has other pin places in today's library: refreshing every symbol left its wires beside the pins, 11 nets
    cut, and the answer said only "updated". Now that symbol stays and is named; asked for by name it is refreshed, and told."""
    from kicad_mcp.lib import custom_parts as CP
    from kicad_mcp.design.sync import get_netlist
    sch, proj = project["schematic"], project["project"]
    pins = [{"number": "1", "name": "A"}, {"number": "2", "name": "B"}]
    lib = CP.create_symbol(proj, "MOVES", pins)["lib_id"]
    ref = SC.add_symbol(sch, lib, 101.6, 101.6)["ref"]
    r = SC.add_symbol(sch, "Device:R", 50.8, 50.8)["ref"]
    SC.label_pin(sch, f"{ref}.1", "N1")
    SC.label_pin(sch, f"{r}.1", "N1")
    nets = lambda: {frozenset(n["pins"]) for n in get_netlist(sch)["nets"]}  # noqa: E731
    before = nets()
    assert frozenset([f"{ref}.1", f"{r}.1"]) in before
    M.set_symbol_pin_type(sch, r, "1", "power_out")
    CP.create_symbol(proj, "MOVES", [{"number": str(i), "name": f"P{i}"} for i in range(3, 12)] + pins, overwrite=True)
    out = M.update_symbol_from_library(sch)
    assert out["updated"] == ["Device:R"] and "cut" in out["would_rewire"][lib], out
    assert nets() == before
    out = M.update_symbol_from_library(sch, lib)
    assert out["updated"] == [lib] and "cut" in out["nets_changed"][lib] and nets() != before, out


def test_update_from_library_follows_a_changed_project_library(project):
    """Editing a project library symbol (more pins) and refreshing gives the placed symbol the new
    pin list, pin uuid entries included, and kicad-cli still loads it."""
    from kicad_mcp.lib import custom_parts as CP
    sch, proj = project["schematic"], project["project"]
    pins = [{"number": "1", "name": "A"}, {"number": "2", "name": "B"}]
    lib = CP.create_symbol(proj, "PART", pins)["lib_id"]
    ref = SC.add_symbol(sch, lib, 101.6, 101.6)["ref"]
    CP.create_symbol(proj, "PART", pins + [{"number": "3", "name": "C", "type": "input"}], overwrite=True)
    out = M.update_symbol_from_library(sch)
    assert lib in out["updated"], out
    got = sorted(p["pin"] for p in SC.get_symbol_pins(sch, ref))
    assert got == [f"{ref}.1", f"{ref}.2", f"{ref}.3"], got
    _, _, t = SC.Sch(sch).find_symbol(ref)
    from kicad_mcp.kicad import sexpr as S
    assert sorted(p[1] for p in S.find(t, "pin")) == ["1", "2", "3"]
    _loads(sch)


def test_pin_and_library_tools_refuse_hostile_input(project):
    sch = project["schematic"]
    r = SC.add_symbol(sch, "Device:R", 50.8, 50.8)["ref"]
    bad = [(r, "9", "input"), (r, "1", "sideways"), ("Q77", "1", "input"), ("Nope:Nope", "1", "input"),
           (r, "", "input"), ("", "1", "input"), (r, None, "input"), ("upd", "Nope:Nope", None)]

    def f(case):
        if case[0] == "upd":
            return M.update_symbol_from_library(sch, case[1])
        return M.set_symbol_pin_type(sch, *case)

    before = Path(sch).read_text(encoding="utf-8")
    P.never_crashes(f, lambda rng: rng.choice(bad), allowed=ALLOWED, seeds=range(40))
    assert Path(sch).read_text(encoding="utf-8") == before


# ----------------------------------------------------------------------------- bulk fields
def _gen_bulk(rng):
    sel = rng.choice(["refs", "ref_regex", "value_equals", "value_regex", "lib_id_regex"])
    arg = {"refs": rng.sample(["R1", "C1", "D1", "R2", "C2", "D2", "R3", "X9"], rng.randint(1, 4)),
           "ref_regex": rng.choice([r"R\d+", r"C.*", r"[RD]1", r"^D"]),
           "value_equals": rng.choice(["V0", "V1", "V3", "nothing"]),
           "value_regex": rng.choice([r"V[0-2]", r"V\d", r"5"]),
           "lib_id_regex": rng.choice([r"Device:R", r"Device:(C|LED)", r"LED"])}[sel]
    return {"field": rng.choice(["MPN", "LCSC", "Manufacturer", "Value"]), "value": f"val{rng.randint(0, 99)}",
            sel: arg}


def test_bulk_field_sets_exactly_the_selected_symbols(project):
    """set_fields_bulk sets the field on every symbol the selector matches and on no other; every
    other field of every symbol is left as it was."""
    sch = project["schematic"]
    _parts(sch, 6)

    def snapshot():
        out = {}
        for _, _, t in SC.Sch(sch).placed():
            from kicad_mcp.kicad import sexpr as S
            out[SC._prop(t, "Reference")] = {p[1]: p[2] for p in S.find(t, "property")} | {"lib_id": S.first(t, "lib_id")[1]}
        return out

    def f(case):
        before = snapshot()
        out = M.set_fields_bulk(sch, **case)
        return before, out, snapshot()

    def holds(case, res):
        before, out, after = res
        field, value = case["field"], case["value"]

        def picked(ref, props):
            if "refs" in case:
                return ref in case["refs"]
            if "ref_regex" in case:
                return re.fullmatch(case["ref_regex"], ref) is not None
            if "value_equals" in case:
                return props.get("Value") == case["value_equals"]
            if "value_regex" in case:
                return re.fullmatch(case["value_regex"], props.get("Value") or "") is not None
            return re.fullmatch(case["lib_id_regex"], props["lib_id"]) is not None

        want = sorted(r for r, p in before.items() if picked(r, p))
        assert sorted(out["changed"] + out["unchanged"]) == want, (out, want)
        for r, p in after.items():
            exp = dict(before[r])
            if r in want:
                exp[field] = value
            assert p == exp, f"{r}: {p} != {exp}"
        if "refs" in case:
            assert sorted(out["not_found"]) == sorted(set(case["refs"]) - set(before)), out

    P.postcondition(f, _gen_bulk, holds, seeds=range(40))
    _loads(sch)
    assert any(r["MPN"] for r in _bom(sch).values())


def test_bulk_field_refuses_hostile_input(project):
    sch = project["schematic"]
    _parts(sch, 2)
    bad = [{"field": "MPN", "value": "x"}, {"field": "", "value": "x", "refs": ["R1"]},
           {"field": "Reference", "value": "x", "refs": ["R1"]}, {"field": "MPN", "value": "x", "ref_regex": "("},
           {"field": "MPN", "value": "x", "value_regex": "[", "refs": ["R1"]}, {"field": "M\nPN", "value": "x", "refs": ["R1"]},
           {"field": "MPN", "value": None, "refs": ["R1"]}, {"field": "MPN", "value": "x", "refs": "R1"},
           {"field": "MPN", "value": "x", "refs": []}, {"field": "ki_keywords", "value": "x", "refs": ["R1"]}]
    before = Path(sch).read_text(encoding="utf-8")
    P.never_crashes(lambda c: M.set_fields_bulk(sch, **c), lambda rng: rng.choice(bad), allowed=ALLOWED, seeds=range(40))
    assert Path(sch).read_text(encoding="utf-8") == before


# ----------------------------------------------------------------------------- hierarchy
def _gen_reused_sheet_ops(rng):
    return [(rng.choice(["Lite", "Pro"]), rng.randint(0, 1), rng.random() < 0.7) for _ in range(rng.randint(1, 4))]


def test_variants_follow_each_copy_of_a_reused_sheet(project):
    """With one sub-sheet used twice (R1 in copy A, R2 in copy B), a variant can make one copy's
    part DNP and not the other's: kicad-cli's per-variant BOM agrees with the obvious model, and a
    bulk field edit by instance reference reaches the shared sheet file."""
    from kicad_mcp.sch import hierarchy as H
    root = project["schematic"]
    H.add_sheet(root, "A", 50.8, 50.8)
    H.add_sheet(root, "B", 101.6, 50.8, file="A.kicad_sch")
    sub = str(Path(root).parent / "A.kicad_sch")
    SC.add_symbol(sub, "Device:R", 50.8, 50.8, value="10k")
    H.fix_instances(root)
    bom = _bom(root)
    refs = sorted(bom)
    assert len(refs) == 2, bom

    def run(ops):
        for v in M.list_variants(root)["variants"]:
            M.delete_variant(root, v["name"])
        for v, i, dnp in ops:
            M.set_variant_dnp(root, v, [refs[i]], dnp=dnp)
        return {v: sorted(r for r, row in _bom(root, v).items() if row["DNP"]) for v in {o[0] for o in ops}}

    def reference(ops):
        m = {}
        for v, i, dnp in ops:
            m[(v, refs[i])] = dnp
        return {v: sorted(r for r in refs if m.get((v, r))) for v in {o[0] for o in ops}}

    P.matches_reference(run, reference, _gen_reused_sheet_ops, seeds=range(4))
    out = M.set_fields_bulk(root, "MPN", "RC0603", refs=[refs[1]])
    assert out["changed"] and not out["not_found"], out
    assert all(row["MPN"] == "RC0603" for row in _bom(root).values()), "one symbol, two instances: both get it"
    _cli("sch", "erc", "-o", str(Path(root).with_suffix(".erc.rpt")), root)


def test_a_part_with_a_drawing_of_its_own_is_not_called_missing(project):
    """KiCad keeps an edited part's drawing under a name of its own (R_1) beside the library's. Catches: "missing": ["R_1"], as if the library lacked it; the way
    the answer gives to put the library's in not doing that."""
    from kicad_mcp.sch.sch_project_more import replace_symbol
    sch = project["schematic"]
    r1, r2 = (SC.add_symbol(sch, "Device:R", 50.8 + 25.4 * i, 50.8)["ref"] for i in range(2))
    text = Path(sch).read_text(encoding="utf-8")
    i = text.index('(symbol "Device:R"')
    own = text[i:SC.S.block_end(text, i)]
    text = text.replace(own, own + "\n\t\t" + own.replace('"Device:R"', '"R_1"', 1).replace('"R_0_1"', '"R_1_0_1"').replace('"R_1_1"', '"R_1_1_1"'), 1)
    at = text.rindex('(lib_id "Device:R")')
    Path(sch).write_text(text[:at] + '(lib_name "R_1")\n\t\t' + text[at:], encoding="utf-8")
    out = M.update_symbol_from_library(sch)
    assert out["missing"] == [] and out["own_drawing"] == {"R_1": f"Device:R ({r2})"}, out
    replace_symbol(sch, r2, "Device:R")
    out = M.update_symbol_from_library(sch)
    assert "own_drawing" not in out and out["missing"] == [], out
    _loads(sch)

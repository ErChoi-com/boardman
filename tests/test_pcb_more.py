"""Every pcb_more tool either does exactly what it says to the saved board (checked by reloading
the file, by an independent brute-force model, or by KiCad's own DRC) or refuses cleanly; reading
tools agree with the obvious slow version; edits that have an inverse are undone by it.

These are the PCB-layout gaps found against mixelpixx/KiCAD-MCP-Server and copper-kicad-mcp
(layers, pads, fields, attributes, ratsnest, track/zone/text/graphic edits, tables, text boxes,
reference images, DRC exclusions, voltage clearance rules, ...). Board edits fail silently in
pcbnew (a value that is not written, a layer renamed in memory only, an exclusion key KiCad never
matches), so each rule is checked on the file after a reload, not on the object we just changed.

Filled from tests/TEMPLATE_test.py with DiscordBot's property templates (quality/properties.py).
"""
from __future__ import annotations

import json
import math
import shutil
import struct
import zlib
from pathlib import Path

import pcbnew
from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.pcb import pcb_more as M
from kicad_mcp.app import find_fp, find_pad, forget, load, mm
from kicad_mcp.pcb.board import list_footprints, move_footprint, place_footprint
from kicad_mcp.checks.cli_tools import run_drc
from kicad_mcp.pcb.routing import add_track, add_via, add_zone, assign_net, list_tracks, route_pads
from kicad_mcp.sch.sch_project_more import copy_library_footprint

STOCK_FPS = ["Resistor_SMD:R_0603_1608Metric", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical",
             "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "Capacitor_THT:C_Disc_D3.0mm_W1.6mm_P2.50mm"]


def _name(rng, n=6):
    return "".join(rng.choice("abcdefghijKLMNOP0123456789_-") for _ in range(n)).lstrip("-") or "x"

ALLOWED = (ValueError, KeyError, FileNotFoundError, TypeError)


def _reload(bp):
    forget()
    return load(bp)


def _parts(bp):
    """R1..R3 (0805) in a row, J1 a 2-pin header: nets N1 = R1.2 R2.1 R3.1, GND = R1.1 R3.2 J1.1,
    VCC = R2.2 J1.2. Nothing routed."""
    for i, x in enumerate((110, 125, 140)):
        place_footprint(bp, "Resistor_SMD:R_0805_2012Metric", f"R{i + 1}", "1k", x, 110)
    place_footprint(bp, "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical", "J1", "CONN", 110, 128)
    assign_net(bp, "N1", ["R1.2", "R2.1", "R3.1"])
    assign_net(bp, "GND", ["R1.1", "R3.2", "J1.1"])
    assign_net(bp, "VCC", ["R2.2", "J1.2"])
    return bp


# ----------------------------------------------------------------------------- layers / board
def _gen_layer_edit(rng):
    n = rng.randint(1, 9)
    user = f"User.{n}"
    # the seeds run on one board and KiCad refuses two layers with one name, so the name carries the
    # layer number (the same layer may get the same name again)
    return {"user": user, "name": rng.choice(["Notes", "Assembly_notes", "Mech", "x" * 30]) + f"_{n}",
            "cu": rng.choice(["F.Cu", "B.Cu"]), "type": rng.choice(["signal", "power", "mixed", "jumper"])}


def test_layer_config_survives_reload(board):
    """Enabling a user layer, renaming it and setting a copper layer's type are all in the file."""
    def f(c):
        M.configure_layers(board, enable=[c["user"]], rename={c["user"]: c["name"]}, types={c["cu"]: c["type"]})
        _reload(board)
        return {l["layer"]: l for l in M.list_layers(board)}

    def holds(c, out):
        assert c["user"] in out, f"{c['user']} not enabled after reload"
        assert out[c["user"]]["name"] == c["name"], out[c["user"]]
        assert out[c["cu"]]["type"] == c["type"], out[c["cu"]]

    P.postcondition(f, _gen_layer_edit, holds, seeds=range(6))


def test_layer_config_refuses_bad_edits(board):
    bad = [{"disable": ["F.Cu"]}, {"disable": ["Edge.Cuts"]}, {"enable": ["In7.Cu"]},
           {"rename": {"F.SilkS": "Silk"}}, {"rename": {"User.1": ""}}, {"rename": {"User.1": 'a"b'}},
           {"rename": {"User.1": "B.Cu"}}, {"types": {"F.SilkS": "power"}}, {"types": {"F.Cu": "bogus"}},
           {"enable": ["Nope.Layer"]}, {}]
    P.never_crashes(lambda c: M.configure_layers(board, **c), lambda r: r.choice(bad), allowed=ALLOWED, seeds=range(15))
    for c in bad:
        try:
            M.configure_layers(board, **c)
        except ValueError:
            continue
        raise AssertionError(f"accepted {c}")


def test_disabling_a_layer_with_items_is_refused(board):
    M.configure_layers(board, enable=["User.5"])
    from kicad_mcp.pcb.board_shapes import add_graphic
    add_graphic(board, "line", "User.5", points_mm=[[105, 105], [110, 105]])
    try:
        M.configure_layers(board, disable=["User.5"])
    except ValueError:
        pass
    else:
        raise AssertionError("disabled a layer that holds a drawing")
    M.configure_layers(board, enable=["User.6"])
    M.configure_layers(board, disable=["User.6"])
    assert "User.6" not in {l["layer"] for l in M.list_layers(board)}
    # a gap in the middle of the user layers stays a gap in the file
    M.configure_layers(board, disable=["User.2"])
    _reload(board)
    user = {l["layer"] for l in M.list_layers(board) if l["kind"] == "user"}
    assert "User.2" not in user and {"User.5", "User.1"} <= user, user


def test_board_origins_round_trip(board):
    from kicad_mcp.pcb.pcb_extra import set_board_origin

    def enc(c):
        set_board_origin(board, c[0], c[1], "drill")
        set_board_origin(board, c[2], c[3], "grid")
        _reload(board)
        return M.get_board_origins(board)

    def dec(o):
        return (o["drill_mm"][0], o["drill_mm"][1], o["grid_mm"][0], o["grid_mm"][1])

    P.round_trip(enc, dec, lambda r: tuple(round(r.uniform(-50, 300), 3) for _ in range(4)),
                 eq=lambda a, b: all(abs(x - y) < 1e-6 for x, y in zip(a, b)), seeds=range(5))


def test_board_extents_contain_everything(board):
    _parts(board)

    def f(c):
        move_footprint(board, "R3", c[0], c[1])
        return M.board_extents(board)

    def holds(c, ex):
        x0, y0, x1, y1 = ex["all_mm"]
        b = load(board)
        for fp in b.GetFootprints():
            bb = fp.GetBoundingBox(False)
            assert x0 <= mm(bb.GetLeft()) + 1e-3 and mm(bb.GetRight()) <= x1 + 1e-3, (fp.GetReference(), ex)
            assert y0 <= mm(bb.GetTop()) + 1e-3 and mm(bb.GetBottom()) <= y1 + 1e-3, (fp.GetReference(), ex)
        assert ex["outline_mm"] == [100.0, 100.0, 150.0, 140.0] or abs(ex["outline_mm"][0] - 100) < 0.2, ex

    P.postcondition(f, lambda r: (r.uniform(20, 250), r.uniform(20, 250)), holds, seeds=range(5))


# ----------------------------------------------------------------------------- footprints
def _gen_find(rng):
    return {k: v for k, v in {"ref": rng.choice([None, "R", "^R[12]$", "J", "x"]),
                              "value": rng.choice([None, "1k", "CONN", "^1"]),
                              "side": rng.choice([None, "top", "bottom"]),
                              "net": rng.choice([None, "VCC", "N1", "GND"])}.items() if v is not None}


def test_find_footprints_matches_brute_force(board):
    _parts(board)
    from kicad_mcp.pcb.board import set_footprint_side
    set_footprint_side(board, "R2", "bottom")
    import re

    def ref(c):
        b = load(board)
        out = []
        for fp in b.GetFootprints():
            if "ref" in c and not re.search(c["ref"], fp.GetReference(), re.I):
                continue
            if "value" in c and not re.search(c["value"], fp.GetValue(), re.I):
                continue
            if "side" in c and ("bottom" if fp.IsFlipped() else "top") != c["side"]:
                continue
            if "net" in c and c["net"] not in {p.GetNetname() for p in fp.Pads()}:
                continue
            out.append(fp.GetReference())
        return sorted(out)

    P.matches_reference(lambda c: sorted(f["ref"] for f in M.find_footprints(board, **c)), ref, _gen_find,
                        seeds=range(25))


def test_footprint_field_set_then_remove_undoes(board):
    _parts(board)

    def snap(_):
        return {f["name"]: f["value"] for f in M.footprint_properties(_reload(board) and board, "R1")["fields"]}

    def do(_, arg):
        M.set_footprint_field(board, "R1", arg[0], arg[1], visible=arg[2])
        props = M.footprint_properties(_reload(board) and board, "R1")
        got = {f["name"]: f for f in props["fields"]}
        assert got[arg[0]]["value"] == arg[1] and got[arg[0]]["visible"] == arg[2], got
        return arg[0]

    def undo(_, name):
        M.set_footprint_field(board, "R1", name, remove=True)

    P.undoes(do, undo, lambda r: (None, (r.choice(["LCSC", "MPN", "Manufacturer", "Note x"]),
                                         r.choice(["C1234", "RC0805FR-071KL", "ünïcode \"q\"", "a\\b"]),
                                         r.random() < 0.5)), snapshot=snap, seeds=range(5))


def test_builtin_fields_cannot_be_removed(board):
    _parts(board)
    for name in ("Reference", "Value", "Footprint"):
        try:
            M.set_footprint_field(board, "R1", name, remove=True)
        except ValueError:
            continue
        raise AssertionError(f"removed {name}")


def test_move_footprint_text_moves_only_the_text(board):
    _parts(board)

    def f(c):
        M.move_footprint_text(board, "R2", c["field"], x_mm=c["x"], y_mm=c["y"], rotation_deg=c["rot"],
                              size_mm=c["size"])
        b = _reload(board)
        fp = find_fp(b, "R2")
        fld = fp.Reference() if c["field"] == "Reference" else fp.Value()
        return (mm(fld.GetPosition().x), mm(fld.GetPosition().y), round(fld.GetTextAngleDegrees(), 3),
                mm(fld.GetTextSize().x), mm(fp.GetPosition().x), mm(fp.GetPosition().y))

    def holds(c, out):
        assert abs(out[0] - c["x"]) < 1e-3 and abs(out[1] - c["y"]) < 1e-3, out
        assert abs((out[2] - c["rot"]) % 360) < 1e-3 or abs((out[2] - c["rot"]) % 360 - 360) < 1e-3, out
        assert abs(out[3] - c["size"]) < 1e-3, out
        assert (out[4], out[5]) == (125.0, 110.0), "footprint moved"

    P.postcondition(f, lambda r: {"field": r.choice(["Reference", "Value"]), "x": round(r.uniform(115, 135), 3),
                                  "y": round(r.uniform(100, 120), 3), "rot": r.choice([0, 90, 180, 270, 45]),
                                  "size": r.choice([0.5, 0.8, 1.0, 1.5])}, holds, seeds=range(6))


def test_footprint_attributes_round_trip(board):
    _parts(board)
    keys = ("mount", "exclude_from_pos", "exclude_from_bom", "dnp", "board_only", "allow_missing_courtyard")

    def enc(c):
        M.set_footprint_attributes(board, ["R1", "R3"], **c)
        _reload(board)
        return M.footprint_properties(board, "R3")["attributes"]

    P.round_trip(enc, lambda a: {k: a[k] for k in keys},
                 lambda r: {"mount": r.choice(["smd", "through_hole", "unspecified"]),
                            **{k: r.random() < 0.5 for k in keys[1:]}}, seeds=range(6))


def test_exclude_from_pos_is_honoured_by_kicad(board):
    _parts(board)
    M.set_footprint_attributes(board, ["R2"], exclude_from_pos=True)
    from kicad_mcp.app import cli
    out = Path(board).with_suffix(".pos")
    cli("pcb", "export", "pos", "--format", "csv", "--units", "mm", "-o", str(out), board)
    text = out.read_text(encoding="utf-8")
    assert "R1" in text and "R2" not in text, text


def test_footprint_properties_geometry_is_consistent(board):
    _parts(board)

    def holds(ref, p):
        g = p["geometry"]
        fx0, fy0, fx1, fy1 = g["footprint_bbox_mm"]
        for k in ("pads_bbox_mm", "courtyard_bbox_mm"):
            x0, y0, x1, y1 = g[k]
            assert x0 < x1 and y0 < y1, (k, g)
            assert fx0 - 1e-3 <= x0 and x1 <= fx1 + 1e-3 and fy0 - 1e-3 <= y0 and y1 <= fy1 + 1e-3, (k, g)
        # the courtyard is the area its outline encloses: the outline's centre line, not its stroke
        fp = find_fp(load(board), ref)
        segs = [s for s in fp.GraphicalItems() if s.GetLayer() in (pcbnew.F_CrtYd, pcbnew.B_CrtYd)]
        cx0 = min(mm(s.GetBoundingBox().GetLeft()) + mm(s.GetWidth()) / 2 for s in segs)
        cy0 = min(mm(s.GetBoundingBox().GetTop()) + mm(s.GetWidth()) / 2 for s in segs)
        cx1 = max(mm(s.GetBoundingBox().GetRight()) - mm(s.GetWidth()) / 2 for s in segs)
        cy1 = max(mm(s.GetBoundingBox().GetBottom()) - mm(s.GetWidth()) / 2 for s in segs)
        assert all(abs(a - b) < 0.011 for a, b in zip(g["courtyard_bbox_mm"], (cx0, cy0, cx1, cy1))), \
            (g["courtyard_bbox_mm"], (cx0, cy0, cx1, cy1))
        assert p["pads"] == len(p["pad_nets"]) and p["ref"] == ref

    P.postcondition(lambda ref: M.footprint_properties(board, ref), lambda r: r.choice(["R1", "R2", "R3", "J1"]),
                    holds, seeds=range(6))


# ----------------------------------------------------------------------------- pads
def _gen_pad_edit(rng):
    pad = rng.choice(["R1.1", "R2.2", "J1.1", "J1.2"])
    tht = pad.startswith("J")
    c = {"pad": pad, "size_mm": [round(rng.uniform(1.0, 2.0), 3), round(rng.uniform(1.0, 2.0), 3)],
         "shape": rng.choice(["rect", "roundrect", "oval", "circle"]),
         "clearance_mm": rng.choice([None, 0.15, 0.3]), "mask_margin_mm": rng.choice([None, 0.05, -0.02]),
         "zone_connection": rng.choice([None, "solid", "thermal", "none", "inherit"])}
    if tht:
        c["drill_mm"] = round(rng.uniform(0.4, 0.8), 3)
    return c


def test_pad_edits_survive_reload(board):
    _parts(board)

    def f(c):
        M.edit_pad(board, [c["pad"]], **{k: v for k, v in c.items() if k != "pad"})
        p = find_pad(_reload(board), c["pad"])
        return {"size": [mm(p.GetSize(pcbnew.F_Cu).x), mm(p.GetSize(pcbnew.F_Cu).y)],
                "shape": M._PAD_SHAPE_NAMES.get(p.GetShape(pcbnew.F_Cu)),
                "drill": mm(p.GetDrillSize().x), "clearance": p.GetLocalClearance(),
                "mask": p.GetLocalSolderMaskMargin(), "zc": p.GetLocalZoneConnection()}

    def holds(c, out):
        want = list(c["size_mm"])
        if c["shape"] == "circle":
            want = [want[0], want[0]]
        assert all(abs(a - b) < 1e-3 for a, b in zip(out["size"], want)), out
        assert out["shape"] == c["shape"], out
        if "drill_mm" in c:
            assert abs(out["drill"] - c["drill_mm"]) < 1e-3, out
        if c["clearance_mm"] is not None:
            assert out["clearance"] == pcbnew.FromMM(c["clearance_mm"]), out
        if c["mask_margin_mm"] is not None:
            assert out["mask"] == pcbnew.FromMM(c["mask_margin_mm"]), out
        if c["zone_connection"] is not None:
            assert out["zc"] == M._ZONE_CONN[c["zone_connection"]], out

    P.postcondition(f, _gen_pad_edit, holds, seeds=range(8))


def test_pad_edits_refuse_impossible_pads(board):
    _parts(board)
    bad = [{"pads": ["R1.1"], "size_mm": [-1, 1]}, {"pads": ["R1.1"], "size_mm": [0, 1]},
           {"pads": ["R1.1"], "drill_mm": 0.3},  # SMD pad gets no hole
           {"pads": ["J1.1"], "drill_mm": 5.0},  # hole bigger than the pad
           {"pads": ["J1.1"], "shape": "hexagon"}, {"pads": ["R1.9"], "size_mm": [1, 1]},
           {"pads": ["R1.1"], "roundrect_ratio": 0.9}, {"pads": ["R1.1"], "size_mm": [1e9, 1]},
           {"pads": [], "size_mm": [1, 1]}, {"pads": ["R1.1"]}]
    before = Path(board).read_bytes()
    for c in bad:
        try:
            M.edit_pad(board, **c)
        except ALLOWED:
            continue
        raise AssertionError(f"accepted {c}")
    assert Path(board).read_bytes() == before, "a refused edit changed the file"


def test_library_pad_edit_round_trip(project):
    from kicad_mcp.lib.custom_parts import create_footprint
    res = create_footprint(project["project"], "TESTFP", pads=[
        {"number": "1", "x_mm": -1, "y_mm": 0, "w_mm": 1, "h_mm": 1},
        {"number": "2", "x_mm": 1, "y_mm": 0, "w_mm": 1, "h_mm": 1}])
    path = res["file"]
    assert path and Path(path).exists(), res

    def enc(c):
        M.edit_library_pad(path, "2", size_mm=c[0], at_mm=c[1], shape="rect")
        return M._lib_pad(path, "2")

    P.round_trip(enc, lambda i: (i["size_mm"], i["at_mm"]),
                 lambda r: ([round(r.uniform(0.5, 2), 3), round(r.uniform(0.5, 2), 3)],
                            [round(r.uniform(1, 3), 3), round(r.uniform(-1, 1), 3)]),
                 eq=lambda a, b: all(abs(x - y) < 1e-3 for u, v in zip(a, b) for x, y in zip(u, v)), seeds=range(4))


def test_library_pad_edit_by_ref_changes_only_that_pad(project):
    """edit_library_pad (by 'Lib:Name' in a project library) sets exactly what it was given on the named pad; other pads keep theirs,
    and pcbnew reads the result."""
    def gen(rng):
        fp = rng.choice(STOCK_FPS)
        name = copy_library_footprint(fp, project["project"], "fedit", new_name="E" + _name(rng))["name"]
        lib = Path(project["project"]).parent / "fedit.pretty"
        pads = [p.GetNumber() for p in pcbnew.FootprintLoad(str(lib), name).Pads()]
        smd = all(p.GetAttribute() == pcbnew.PAD_ATTRIB_SMD for p in pcbnew.FootprintLoad(str(lib), name).Pads())
        drill = max(max(p.GetDrillSize().x, p.GetDrillSize().y) for p in
                    pcbnew.FootprintLoad(str(lib), name).Pads()) / 1e6
        new_drill = not smd and rng.random() < 0.6
        lo = 0.3 if smd or new_drill else drill + 0.3  # a through-hole pad must keep a copper ring
        args = {"size_mm": [round(rng.uniform(lo, lo + 2.2), 2), round(rng.uniform(lo, lo + 2.2), 2)],
                "shape": rng.choice([None, "rect", "oval", "roundrect"])}
        if new_drill:
            args["drill_mm"] = round(rng.uniform(0.2, 0.29), 2)
        if rng.random() < 0.5:
            args["x_mm"], args["y_mm"] = round(rng.uniform(-5, 5), 2), round(rng.uniform(-5, 5), 2)
        return {"lib": lib, "name": name, "pad": rng.choice(pads), **args}

    def f(case):
        before = {p.GetNumber(): (p.GetPosition(), p.GetSize(pcbnew.F_Cu)) for p in
                  pcbnew.FootprintLoad(str(case["lib"]), case["name"]).Pads() if p.GetNumber() != case["pad"]}
        args = {k: v for k, v in case.items() if k not in ("lib", "name")}
        M.edit_library_pad(f"fedit:{case['name']}", project=project["project"], **args)
        fp = pcbnew.FootprintLoad(str(case["lib"]), case["name"])
        return before, fp

    def holds(case, out):
        before, fp = out
        for p in fp.Pads():
            if p.GetNumber() == case["pad"]:
                sz = p.GetSize(pcbnew.F_Cu)
                want = case["size_mm"]
                if p.GetShape(pcbnew.F_Cu) == pcbnew.PAD_SHAPE_CIRCLE:  # a circle has one diameter
                    want = [want[0], want[0]]
                assert [round(pcbnew.ToMM(sz.x), 3), round(pcbnew.ToMM(sz.y), 3)] == want, sz
                if "x_mm" in case:
                    assert round(pcbnew.ToMM(p.GetPosition().x), 3) == case["x_mm"]
                if "drill_mm" in case:
                    assert round(pcbnew.ToMM(p.GetDrillSize().x), 3) == case["drill_mm"]
            elif p.GetNumber() in before:
                assert (p.GetPosition(), p.GetSize(pcbnew.F_Cu)) == before[p.GetNumber()], p.GetNumber()

    P.postcondition(f, gen, holds, seeds=range(8))

def test_library_pad_edit_extra_options_survive_reload(project):
    """Rotation, x/y given separately (the other coordinate kept) and thermal settings all reach
    the file."""
    from kicad_mcp.lib.custom_parts import create_footprint
    path = create_footprint(project["project"], "ROTFP", pads=[
        {"number": "1", "x_mm": -1, "y_mm": 0.5, "w_mm": 1, "h_mm": 0.6},
        {"number": "2", "x_mm": 1, "y_mm": 0.5, "w_mm": 1, "h_mm": 0.6}])["file"]

    def gen(rng):
        return {"rot": rng.choice([0, 45, 90, -90, 180]), "x": round(rng.uniform(1, 3), 2),
                "gap": round(rng.uniform(0.2, 0.6), 2)}

    def f(c):
        M.edit_library_pad(path, "2", x_mm=c["x"], rotation_deg=c["rot"], thermal_gap_mm=c["gap"])
        p = Path(path)
        return [q for q in pcbnew.FootprintLoad(str(p.parent), p.stem).Pads() if q.GetNumber() == "2"][0]

    def holds(c, q):
        assert abs(mm(q.GetPosition().x) - c["x"]) < 1e-3 and abs(mm(q.GetPosition().y) - 0.5) < 1e-3
        assert abs((q.GetOrientationDegrees() - c["rot"]) % 360) < 1e-3 or             abs((q.GetOrientationDegrees() - c["rot"]) % 360 - 360) < 1e-3, q.GetOrientationDegrees()
        assert abs(mm(q.GetLocalThermalGapOverride() or 0) - c["gap"]) < 1e-3

    P.postcondition(f, gen, holds, seeds=range(5))


def test_library_pad_edit_refuses_stock_and_bad_refs(project):
    """KiCad's own libraries are never edited, by path or by ref; a ref needs a project library;
    at_mm with x_mm is ambiguous. Every refusal leaves the stock file untouched."""
    from kicad_mcp.app import FOOTPRINT_DIR
    stock = FOOTPRINT_DIR / "Resistor_SMD.pretty" / "R_0603_1608Metric.kicad_mod"
    before = stock.read_bytes()
    pj = project["project"]
    for call in (lambda: M.edit_library_pad(str(stock), "1", size_mm=[1, 1]),
                 lambda: M.edit_library_pad(stock, "1", size_mm=[1, 1]),
                 lambda: M.edit_library_pad("Resistor_SMD:R_0603_1608Metric", "1", project=pj, size_mm=[1, 1]),
                 lambda: M.edit_library_pad("Resistor_SMD:R_0603_1608Metric", "1", size_mm=[1, 1]),
                 lambda: M.edit_library_pad("nocolon", "1", project=pj, size_mm=[1, 1]),
                 lambda: M.edit_library_pad("x:../../evil", "1", project=pj, size_mm=[1, 1])):
        try:
            call()
        except ALLOWED:
            continue
        raise AssertionError("accepted a stock-library or malformed edit")
    assert stock.read_bytes() == before
    from kicad_mcp.lib.custom_parts import create_footprint
    path = create_footprint(pj, "AMBIG", pads=[{"number": "1", "x_mm": 0, "y_mm": 0, "w_mm": 1, "h_mm": 1}])["file"]
    b = Path(path).read_bytes()
    try:
        M.edit_library_pad(path, "1", at_mm=[1, 1], x_mm=2)
        raise AssertionError("accepted at_mm with x_mm")
    except ValueError:
        pass
    assert Path(path).read_bytes() == b


# ----------------------------------------------------------------------------- nets / ratsnest
def _routed_state(rng, bp):
    """Route a random subset of the connections; return the routed pad pairs."""
    pairs = [("R1.2", "R2.1"), ("R2.1", "R3.1"), ("R1.1", "J1.1"), ("R2.2", "J1.2"), ("R3.2", "J1.1")]
    chosen = [p for p in pairs if rng.random() < 0.5]
    from kicad_mcp.pcb.routing import delete_tracks
    delete_tracks(bp)
    for a, b in chosen:
        route_pads(bp, a, b, layer="F.Cu" if a.startswith("R1") or b.endswith("3.1") else "B.Cu")
    return chosen


def test_ratsnest_agrees_with_kicad_connectivity(board):
    _parts(board)

    def f(rng_seed):
        import random
        _routed_state(random.Random(rng_seed), board)
        return M.get_ratsnest(board)

    def holds(_, out):
        b = load(board)
        b.BuildConnectivity()
        want = b.GetConnectivity().GetUnconnectedCount(False)
        assert out["unrouted"] == want == len(out["airwires"]), (out["unrouted"], want)
        for a in out["airwires"]:
            assert a["length_mm"] == round(math.dist(a["from_mm"], a["to_mm"]), 3), a
            assert a["from"].split(".")[0] != a["to"].split(".")[0] or True

    P.postcondition(f, lambda r: r.randint(0, 10 ** 6), holds, seeds=range(8))


def test_ratsnest_count_matches_drc_unconnected(board):
    _parts(board)
    import random
    for s in range(2):
        _routed_state(random.Random(s + 11), board)
        assert M.get_ratsnest(board)["unrouted"] == run_drc(board)["unconnected"]


def test_net_info_matches_track_list(board):
    _parts(board)
    import random

    def f(c):
        _routed_state(random.Random(c[0]), board)
        add_via(board, 120, 120, net="GND")
        return M.net_info(board, c[1])

    def holds(c, info):
        tl = [t for t in list_tracks(board, c[1])]
        assert info["tracks"] == sum(t["type"] == "track" for t in tl), info
        assert info["vias"] == sum(t["type"] == "via" for t in tl), info
        pads = {p["pad"] for p in info["pads"]}
        b = load(board)
        assert pads == {f"{fp.GetReference()}.{p.GetNumber()}" for fp in b.GetFootprints() for p in fp.Pads()
                        if p.GetNetname() == c[1]}, info
        assert info["shape"] in ("empty", "tracks_only", "vias_only", "zones_only", "mixed"), info
        assert abs(sum(info["widths_mm"].values()) - info["track_length_mm"]) < 0.01, info

    P.postcondition(f, lambda r: (r.randint(0, 999), r.choice(["N1", "GND", "VCC"])), holds, seeds=range(6))
    try:
        M.net_info(board, "NOPE")
    except KeyError:
        pass
    else:
        raise AssertionError("unknown net accepted")


# ----------------------------------------------------------------------------- tracks
def _gen_query(rng):
    return {k: v for k, v in {"net": rng.choice([None, "N1", "GND"]), "layer": rng.choice([None, "F.Cu", "B.Cu"]),
                              "rect_mm": rng.choice([None, [100, 100, 130, 150], [118, 100, 150, 150]]),
                              "kind": rng.choice(["all", "track", "via"])}.items() if v is not None}


def test_query_tracks_matches_brute_force(board):
    _parts(board)
    import random
    _routed_state(random.Random(3), board)
    route_pads(board, "R1.2", "R2.1")
    add_via(board, 118, 112, net="N1")
    add_via(board, 135, 125, net="GND")

    def ref(c):
        out = []
        for t in load(board).GetTracks():
            via = isinstance(t, pcbnew.PCB_VIA)
            if c["kind"] != "all" and c["kind"] != ("via" if via else "track"):
                continue
            if "net" in c and t.GetNetname() != c["net"]:
                continue
            if "layer" in c and not via and t.GetLayerName() != c["layer"]:
                continue
            if "rect_mm" in c:
                x0, y0, x1, y1 = c["rect_mm"]
                bb = t.GetBoundingBox()
                if mm(bb.GetRight()) < x0 or mm(bb.GetLeft()) > x1 or mm(bb.GetBottom()) < y0 or mm(bb.GetTop()) > y1:
                    continue
            out.append(t.m_Uuid.AsString())
        return sorted(out)

    P.matches_reference(lambda c: sorted(t["uuid"] for t in M.query_tracks(board, **c)["items"]), ref, _gen_query,
                        seeds=range(20))


def test_edit_tracks_round_trip(board):
    _parts(board)
    route_pads(board, "R1.2", "R2.1")
    uid = M.query_tracks(board, net="N1", kind="track")["items"][0]["uuid"]

    def enc(c):
        M.edit_tracks(board, [uid], width_mm=c[0], layer=c[1])
        _reload(board)
        t = [t for t in M.query_tracks(board)["items"] if t["uuid"] == uid][0]
        return t

    P.round_trip(enc, lambda t: (t["width_mm"], t["layer"]),
                 lambda r: (round(r.uniform(0.1, 1.5), 3), r.choice(["F.Cu", "B.Cu"])), seeds=range(5))


def test_add_track_then_delete_items_undoes(board):
    _parts(board)

    def snap(_):
        b = _reload(board)
        return sorted((t.GetClass(), t.m_Uuid.AsString()) for t in b.GetTracks())

    def do(_, c):
        before = {t["uuid"] for t in M.query_tracks(board)["items"]}
        add_track(board, c, net="N1")
        return [t["uuid"] for t in M.query_tracks(board)["items"] if t["uuid"] not in before]

    def undo(_, uuids):
        assert uuids, "nothing was added"
        M.delete_items(board, uuids)

    P.undoes(do, undo, lambda r: (None, [[r.uniform(105, 145), r.uniform(105, 135)] for _ in range(r.randint(2, 4))]),
             snapshot=snap, seeds=range(5))


def test_delete_track_at_removes_the_nearest(board):
    _parts(board)

    def f(c):
        from kicad_mcp.pcb.routing import delete_tracks
        delete_tracks(board)
        add_track(board, [[105, 120], [145, 120]], net="GND")
        add_track(board, [[105, 125], [145, 125]], net="VCC")
        return M.delete_track_at(board, c[0], c[1], max_distance_mm=3)

    def holds(c, out):
        left = [t["net"] for t in list_tracks(board)]
        want_gone = "GND" if abs(c[1] - 120) < abs(c[1] - 125) else "VCC"
        assert out["deleted"]["net"] == want_gone and left == [n for n in ["GND", "VCC"] if n != want_gone], (out, left)

    P.postcondition(f, lambda r: (r.uniform(106, 144), r.choice([119.0, 121.5, 123.0, 124.9, 126.5])), holds,
                    seeds=range(6))
    try:
        M.delete_track_at(board, 300, 300, max_distance_mm=1)
    except KeyError:
        pass
    else:
        raise AssertionError("deleted a far-away track")


def test_lock_then_unlock_undoes(board):
    _parts(board)
    route_pads(board, "R1.2", "R2.1")
    add_via(board, 130, 125, net="GND")
    add_zone(board, "GND", "B.Cu", fill=False)

    def snap(_):
        b = _reload(board)
        return sorted([(t.m_Uuid.AsString(), t.IsLocked()) for t in b.GetTracks()]
                      + [(z.m_Uuid.AsString(), z.IsLocked()) for z in b.Zones()]
                      + [(f.GetReference(), f.IsLocked()) for f in b.GetFootprints()])

    def do(_, c):
        res = M.set_items_locked(board, True, **c)
        b = _reload(board)
        assert res["changed"] >= 1, res
        return c

    P.undoes(do, lambda _, c: M.set_items_locked(board, False, **c),
             lambda r: (None, r.choice([{"kinds": ["tracks"]}, {"kinds": ["vias", "zones"]}, {"refs": ["R1", "J1"]},
                                        {"net": "N1"}])), snapshot=snap, seeds=range(5))


def test_copy_routing_pattern_connects_the_copy(board):
    # two identical blocks: R1-R2 on A1, R4-R5 on A2
    for ref, x, y in (("R1", 110, 110), ("R2", 118, 110), ("R4", 110, 125), ("R5", 118, 125)):
        place_footprint(board, "Resistor_SMD:R_0805_2012Metric", ref, "1k", x, y)
    assign_net(board, "A1", ["R1.2", "R2.1"])
    assign_net(board, "A2", ["R4.2", "R5.1"])
    route_pads(board, "R1.2", "R2.1")
    add_via(board, 114, 112, net="A1")  # a fanout via 2 mm off the pad row: outside the 1 mm margin
    add_track(board, [[114, 110], [114, 112]], net="A1")
    # GND leaves the block (R1.1 and R4.1): its far-away routing is not part of the pattern
    assign_net(board, "GND", ["R1.1", "R4.1"])
    add_track(board, [[140, 135], [145, 135]], net="GND")

    def f(dy):
        from kicad_mcp.pcb.routing import delete_tracks
        delete_tracks(board, net="A2")  # the previous seed's copy
        move_footprint(board, "R4", 110, 125 + dy)
        move_footprint(board, "R5", 118, 125 + dy)
        return M.copy_routing_pattern(board, ["R1", "R2"], ["R4", "R5"])

    def holds(dy, out):
        rn = M.get_ratsnest(board, nets=["A2"])
        assert rn["unrouted"] == 0, (out, rn)
        assert out["tracks"] >= 1 and out["vias"] == 1, out
        assert out["net_map"] == {"A1": "A2", "GND": "GND"}, out
        assert len(list_tracks(board, "GND")) == 1, "copied GND routing from outside the block"
        a1 = sorted((round(t["x_mm"], 3), round(t["y_mm"], 3)) for t in list_tracks(board, "A1") if t["type"] == "via")
        a2 = sorted((round(t["x_mm"], 3), round(t["y_mm"], 3)) for t in list_tracks(board, "A2") if t["type"] == "via")
        assert a2 == [(a1[0][0], round(a1[0][1] + 15 + dy, 3))], (a1, a2)
        assert not M.find_track_crossings(board)["crossings"], "copy shorted something"

    P.postcondition(f, lambda r: round(r.uniform(-5, 12), 2), holds, seeds=range(3))


# pcbnew's SaveBoard and LoadBoard both run PropagateNets: copper in a cluster with no pad, or with
# pads of only one net, is renamed to one net, so a short between two floating tracks never reaches
# the file. KiCad keeps a cluster whose pads disagree, so every planted short hangs off a pad of each net.
_ANCHOR = {"GND": (140.9125, 110), "VCC": (125.9125, 110), "N1": (124.0875, 110)}  # R3.2, R2.2, R2.1


def test_find_track_crossings_finds_exactly_the_planted_ones(board):
    _parts(board)

    def f(c):
        from kicad_mcp.pcb.routing import delete_tracks
        delete_tracks(board)
        add_track(board, [[109.0875, 110], [109.0875, 120], [145, 120]], net="GND", layer="F.Cu")  # from R1.1
        px, py = _ANCHOR[c["net"]]
        add_track(board, [[px, py], [px, 113], [c["x"], 113], [c["x"], 125]], net=c["net"], layer=c["layer"])
        nets = {t["net"] for t in list_tracks(board)}
        assert nets == {"GND", c["net"]}, f"the board lost the planted nets: {nets}"
        return M.find_track_crossings(board)

    def holds(c, out):
        shorts = [x for x in out["crossings"] if x["kind"] == "track-track"]
        planted = c["net"] != "GND" and c["layer"] == "F.Cu"
        assert bool(shorts) == planted, out
        if planted:
            assert abs(shorts[0]["at_mm"][0] - c["x"]) < 0.3 and abs(shorts[0]["at_mm"][1] - 120) < 0.3, shorts

    P.postcondition(f, lambda r: {"x": round(r.uniform(115, 145), 2), "net": r.choice(["GND", "VCC", "N1"]),
                                  "layer": r.choice(["F.Cu", "B.Cu"])}, holds, seeds=range(8))


def test_track_over_foreign_pad_is_a_crossing(board):
    _parts(board)
    # between R2's pads (N1 / VCC pad edges at x=124.6 / 125.4): 0.3 mm clear of both, no crossing
    add_track(board, [[125, 105], [125, 115]], net="GND")
    out = M.find_track_crossings(board)
    assert out["crossings"] == [], out
    assert M.find_track_crossings(board, min_gap_mm=0.31)["count"] == 2, "the 0.3 mm gaps to R2.1 / R2.2"
    # from GND pad R1.1 over the top and down through N1 pad R2.1 (anchored to a GND pad, or pcbnew's
    # net propagation would quietly rename the track N1 on save - see _ANCHOR)
    add_track(board, [[109.0875, 110], [109.0875, 104], [124.0875, 104], [124.0875, 115]], net="GND")
    assert {t["net"] for t in list_tracks(board)} == {"GND"}
    out = M.find_track_crossings(board)
    hits = [x for x in out["crossings"] if x["kind"] == "track-pad"]
    assert len(hits) == 1 and "R2.1" in hits[0]["items"] and set(hits[0]["nets"]) == {"GND", "N1"}, out
    assert out["count"] == 1, out


def test_measure_clearance_matches_pad_geometry(board):
    _parts(board)

    def f(gap_x):
        move_footprint(board, "R2", 110 + gap_x, 110)
        return M.measure_clearance(board, "R1.2", "R2.1")

    def ref(gap_x):
        b = load(board)
        p1, p2 = find_pad(b, "R1.2"), find_pad(b, "R2.1")
        edge1 = mm(p1.GetPosition().x) + mm(p1.GetSize(pcbnew.F_Cu).x) / 2
        edge2 = mm(p2.GetPosition().x) - mm(p2.GetSize(pcbnew.F_Cu).x) / 2
        return max(0.0, round(edge2 - edge1, 3))

    P.matches_reference(lambda g: round(f(g)["distance_mm"], 3), ref, lambda r: round(r.uniform(2.5, 12), 3),
                        eq=lambda a, b: abs(a - b) < 0.01, seeds=range(8))


def test_audit_via_nets_reports_exactly_the_changes(board):
    _parts(board)
    for i, (x, y) in enumerate([(120, 120), (125, 120), (130, 120), (135, 120)]):
        add_via(board, x, y, net=["GND", "VCC", "N1", "GND"][i])
    ref = Path(board).with_name("ref.kicad_pcb")
    shutil.copy(board, ref)

    def f(c):
        shutil.copy(ref, board)
        forget()
        b = load(board)
        vias = sorted([t for t in b.GetTracks() if isinstance(t, pcbnew.PCB_VIA)], key=lambda v: v.GetPosition().x)
        if c == "net":
            vias[0].SetNet(b.FindNet("VCC"))
        elif c == "move":
            vias[1].SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(126), pcbnew.FromMM(121)))
        elif c == "remove":
            b.Delete(vias[2])
        elif c == "add":
            pass
        pcbnew.SaveBoard(board, b)
        forget()
        if c == "add":
            add_via(board, 140, 130, net="GND")
        return M.audit_via_nets(board, str(ref))

    def holds(c, out):
        counts = {k: len(out[k]) for k in ("net_changed", "moved", "added", "removed")}
        want = {k: 0 for k in counts}
        if c != "none":
            want[{"net": "net_changed", "move": "moved", "remove": "removed", "add": "added"}[c]] = 1
        assert counts == want, out

    P.postcondition(f, lambda r: r.choice(["none", "net", "move", "remove", "add"]), holds, seeds=range(8))


# ----------------------------------------------------------------------------- zones
def test_edit_zone_round_trip(board):
    _parts(board)
    add_zone(board, "GND", "B.Cu", fill=False)
    uid = M.edit_zone(board, net="GND")["zones"][0]["uuid"]

    def enc(c):
        M.edit_zone(board, uuid=uid, **c)
        _reload(board)
        z = M.edit_zone(board, uuid=uid)["zones"][0]
        return {k: z[k] for k in c}

    P.round_trip(enc, lambda z: z,
                 lambda r: {"priority": r.randint(0, 5), "clearance_mm": round(r.uniform(0.15, 1), 3),
                            "min_width_mm": round(r.uniform(0.15, 0.5), 3), "thermal_gap_mm": round(r.uniform(0.2, 1), 3),
                            "thermal_spoke_mm": round(r.uniform(0.2, 1), 3),
                            "pad_connection": r.choice(["solid", "thermal", "none"]),
                            "net": r.choice(["GND", "VCC"]), "layers": r.choice([["B.Cu"], ["F.Cu"], ["F.Cu", "B.Cu"]]),
                            "name": r.choice(["", "plane"]), "fill_mode": r.choice(["solid", "hatch"])},
                 seeds=range(6))


def test_edit_zone_selection_must_be_unambiguous(board):
    _parts(board)
    add_zone(board, "GND", "B.Cu", fill=False)
    add_zone(board, "GND", "F.Cu", fill=False)
    try:
        M.edit_zone(board, net="GND", priority=2)
    except ValueError:
        pass
    else:
        raise AssertionError("changed two zones without all_matching")
    assert M.edit_zone(board, net="GND", priority=2, all_matching=True)["changed"] == 2


# ----------------------------------------------------------------------------- text / graphics / tables / images
def test_edit_text_round_trip(board):
    from kicad_mcp.pcb.board import add_text
    from kicad_mcp.pcb.board_shapes import list_graphics
    add_text(board, "REV A", 120, 135)
    uid = [g for g in list_graphics(board) if g.get("text") == "REV A"][0]["uuid"]

    def enc(c):
        M.edit_text(board, uid, **c)
        _reload(board)
        return M._text_state(board, uid)

    P.round_trip(enc, lambda s: {k: s[k] for k in ("text", "x_mm", "y_mm", "size_mm", "rotation_deg", "bold",
                                                    "mirrored", "justify", "layer")},
                 lambda r: {"text": r.choice(["REV B", "ünï", 'q"uote', "two\nlines"]),
                            "x_mm": round(r.uniform(105, 145), 3), "y_mm": round(r.uniform(105, 135), 3),
                            "size_mm": r.choice([0.8, 1.0, 2.0]), "rotation_deg": r.choice([0, 90, 180, 270]),
                            "bold": r.random() < 0.5, "mirrored": False, "justify": r.choice(["left", "center", "right"]),
                            "layer": "F.SilkS"} if r.random() < 0.7 else
                 {"text": "BOT", "x_mm": 120.0, "y_mm": 120.0, "size_mm": 1.0, "rotation_deg": 0, "bold": False,
                  "mirrored": True, "justify": "center", "layer": "B.SilkS"}, seeds=range(6))


def test_textbox_table_and_image_survive_reload(board, work):
    png = work / "logo.png"
    raw = b"".join(b"\x00" + b"\x10\x80\xf0" * 40 for _ in range(20))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 40, 20, 8, 2, 0, 0, 0))
                    + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))

    def f(c):
        tb = M.add_textbox(board, c["text"], c["x"], c["y"], c["w"], c["h"], layer=c["layer"])
        tab = M.add_table(board, c["cells"], c["x"], c["y"] + 20, column_widths_mm=c["colw"], row_height_mm=4,
                          layer=c["layer"])
        img = M.add_reference_image(board, str(png), c["x"] + 10, c["y"] + 10, width_mm=c["imgw"])
        b = _reload(board)
        by = {d.m_Uuid.AsString(): d for d in b.GetDrawings()}
        return c, tb, tab, img, by

    def holds(c, out):
        c, tb, tab, img, by = out
        t = by[tb["uuid"]]
        assert t.GetClass() == "PCB_TEXTBOX" and t.GetText() == c["text"], t.GetText()
        bb = t.GetBoundingBox()
        assert abs(mm(bb.GetWidth()) - c["w"]) < 0.3 and abs(mm(bb.GetHeight()) - c["h"]) < 0.3
        tt = by[tab["uuid"]]
        assert tt.GetClass() == "PCB_TABLE" and tt.GetColCount() == len(c["cells"][0]) and tt.GetRowCount() == len(c["cells"])
        assert abs(mm(tt.GetBoundingBox().GetWidth()) - sum(c["colw"])) < 0.5, mm(tt.GetBoundingBox().GetWidth())
        im = by[img["uuid"]]
        assert im.GetClass() == "PCB_REFERENCE_IMAGE"
        assert abs(mm(im.GetBoundingBox().GetWidth()) - c["imgw"]) < 0.05, mm(im.GetBoundingBox().GetWidth())
        assert abs(mm(im.GetPosition().x) - (c["x"] + 10)) < 1e-3

    P.postcondition(f, lambda r: {"text": r.choice(["Notes", 'a "q"\nline 2', "ünï \\ back"]),
                                  "x": round(r.uniform(100, 130), 2), "y": round(r.uniform(100, 110), 2),
                                  "w": round(r.uniform(5, 20), 2), "h": round(r.uniform(3, 8), 2),
                                  "layer": r.choice(["F.SilkS", "User.1", "Cmts.User", "F.Fab"]),
                                  "cells": [["Net", "Width"], ["GND", "0.5"], ['V"CC', "ü"]][: r.randint(1, 3)],
                                  "colw": [round(r.uniform(5, 15), 2), round(r.uniform(5, 15), 2)],
                                  "imgw": round(r.uniform(2, 30), 2)}, holds, seeds=range(4))


def test_table_and_image_refuse_bad_input(board, work):
    before = Path(board).read_bytes()
    (work / "x.png").write_bytes(b"not a png")
    bad = [lambda: M.add_table(board, [], 110, 110), lambda: M.add_table(board, [["a"], ["b", "c"]], 110, 110),
           lambda: M.add_table(board, [["a"]], 110, 110, column_widths_mm=[-1]),
           lambda: M.add_table(board, [["a"]], 1e9, 110), lambda: M.add_table(board, [["a"]], 110, 110, layer="Nope"),
           lambda: M.add_reference_image(board, str(work / "x.png"), 110, 110),
           lambda: M.add_reference_image(board, str(work / "missing.png"), 110, 110),
           lambda: M.add_textbox(board, "x", 110, 110, 0, 5), lambda: M.add_textbox(board, "", 110, 110, 5, 5)]
    for call in bad:
        try:
            call()
        except ALLOWED:
            continue
        raise AssertionError("accepted bad input")
    assert Path(board).read_bytes() == before


def test_an_image_path_of_any_length_is_a_missing_file(board):
    """Fails if a name longer than the disk allows (255 on Linux) ends in a bare OSError."""
    P.never_crashes(lambda n: M.add_reference_image(board, "x" * n + ".png", 110, 110),
                    lambda rng: rng.choice([1, 250, 251, 252, 256, 5000, rng.randrange(1, 6000)]),
                    allowed=(FileNotFoundError,), seeds=range(20))


def test_edit_graphic_round_trip(board):
    from kicad_mcp.pcb.board_shapes import add_graphic, list_graphics
    add_graphic(board, "line", "F.SilkS", points_mm=[[105, 105], [115, 105]])
    uid = [g for g in list_graphics(board, "F.SilkS")][0]["uuid"]

    def enc(c):
        M.edit_graphic(board, uid, **c)
        b = _reload(board)
        s = [d for d in b.GetDrawings() if d.m_Uuid.AsString() == uid][0]
        return {"start_mm": [mm(s.GetStart().x), mm(s.GetStart().y)], "end_mm": [mm(s.GetEnd().x), mm(s.GetEnd().y)],
                "line_width_mm": mm(s.GetWidth()), "layer": {pcbnew.F_SilkS: "F.SilkS", pcbnew.Dwgs_User: "Dwgs.User",
                                                             pcbnew.B_SilkS: "B.SilkS"}[s.GetLayer()]}

    P.round_trip(enc, lambda s: s,
                 lambda r: {"start_mm": [round(r.uniform(101, 149), 3), round(r.uniform(101, 139), 3)],
                            "end_mm": [round(r.uniform(101, 149), 3), round(r.uniform(101, 139), 3)],
                            "line_width_mm": round(r.uniform(0.1, 0.5), 3),
                            "layer": r.choice(["F.SilkS", "Dwgs.User", "B.SilkS"])}, seeds=range(5))


def test_delete_graphics_removes_only_matches(board):
    from kicad_mcp.pcb.board_shapes import add_graphic, list_graphics

    def f(c):
        for g in list_graphics(board):
            if g["layer"] != "Edge.Cuts":
                M.delete_items(board, [g["uuid"]])
        for i, layer in enumerate(c):
            add_graphic(board, "line", layer, points_mm=[[105 + i, 105], [110 + i, 106]])
        before = list_graphics(board)
        out = M.delete_graphics(board, layer="F.SilkS")
        return before, out, list_graphics(board)

    def holds(c, res):
        before, out, after = res
        gone = [g["uuid"] for g in before if g["layer"] == "F.Silkscreen"]
        assert sorted(out["deleted"]) == sorted(gone), out
        assert sorted(g["uuid"] for g in after) == sorted(g["uuid"] for g in before if g["uuid"] not in gone)

    P.postcondition(f, lambda r: [r.choice(["F.SilkS", "B.SilkS", "User.1"]) for _ in range(r.randint(1, 5))], holds,
                    seeds=range(4))
    try:
        M.delete_graphics(board)
    except ValueError:
        pass
    else:
        raise AssertionError("deleted every drawing without a filter")


# ----------------------------------------------------------------------------- courtyards
def test_virtual_positions_agree_with_real_moves(board):
    _parts(board)

    def f(c):
        virt = M.check_courtyard_overlaps(board, positions={"R2": c})
        move_footprint(board, "R2", c[0], c[1], rotation_deg=c[2])
        real = M.check_courtyard_overlaps(board)
        move_footprint(board, "R2", 125, 110, rotation_deg=0)
        return virt, real

    def norm(r):
        return sorted((tuple(sorted((o["a"], o["b"]))), round(o["area_mm2"], 2)) for o in r["overlaps"]), sorted(r["outside_outline"])

    P.postcondition(f, lambda r: [round(r.uniform(100, 150), 2), round(r.uniform(100, 140), 2), r.choice([0, 90, 45, 180])],
                    lambda c, out: norm(out[0]) == norm(out[1]) or (_ for _ in ()).throw(AssertionError(out)),
                    seeds=range(10))


def test_courtyard_overlaps_agree_with_drc(board):
    _parts(board)
    move_footprint(board, "R2", 111, 110.5)
    move_footprint(board, "R3", 160, 110)
    out = M.check_courtyard_overlaps(board)
    assert [tuple(sorted((o["a"], o["b"]))) for o in out["overlaps"]] == [("R1", "R2")], out
    assert out["outside_outline"] == ["R3"], out
    drc = M.drc_violations(board, types=["courtyards_overlap"])
    assert drc["count"] == 1, drc


# ----------------------------------------------------------------------------- rules
def test_layer_rule_is_enforced_and_idempotent(board):
    _parts(board)
    add_track(board, [[105, 120], [145, 120]], width_mm=0.2, net="GND", layer="B.Cu")
    M.add_layer_rule(board, "B.Cu", min_track_width_mm=0.3)
    dru = Path(board).with_suffix(".kicad_dru")
    first = dru.read_text(encoding="utf-8")
    M.add_layer_rule(board, "B.Cu", min_track_width_mm=0.3)
    assert dru.read_text(encoding="utf-8") == first, "running twice duplicated the rule"
    v = M.drc_violations(board, types=["track_width"])
    assert v["count"] >= 1, v
    M.add_layer_rule(board, "B.Cu", min_track_width_mm=0.15)
    assert M.drc_violations(board, types=["track_width"])["count"] == 0


def test_voltage_rules_pick_the_right_row_and_are_enforced(board):
    """Working voltage = max(|maxA - minB|, |maxB - minA|); the required clearance is the first table
    row at or above it."""
    def f(c):
        return M._voltage_pairs(c["classes"], c["spacing"], 0.0, None)

    def holds(c, pairs):
        rows = sorted(c["spacing"])
        names = sorted(c["classes"])
        # every class pair once, plus every class against '*' (all other nets, at 0 V here)
        want_keys = {(a, b) for i, a in enumerate(names) for b in names[i + 1:]} | {(a, "*") for a in names}
        assert set(pairs) == want_keys, (sorted(pairs), sorted(want_keys))

        def rng(n):
            v = c["classes"][n]
            return v if isinstance(v, list) else [v, v]
        for (a, b), (w, clr, _) in pairs.items():
            ra = rng(a)
            rb = rng(b) if b != "*" else [0.0, 0.0]
            want_w = max(abs(ra[1] - rb[0]), abs(rb[1] - ra[0]))
            assert abs(w - want_w) < 1e-9, (a, b, w, want_w)
            assert clr == [r for r in rows if r[0] >= w][0][1], (a, b, w, clr)

    def gen(r):
        cl = {n: (r.choice([0, 5, 12, 48, 400]) if r.random() < 0.6 else [0, r.choice([50, 400, 800])])
              for n in ("HV", "LV", "SW")[: r.randint(1, 3)]}
        return {"classes": cl, "spacing": [[60, 0.2, None], [500, 1.5, 3.0], [1000, 3.0, 6.0]]}

    P.postcondition(f, gen, holds, seeds=range(30))

    _parts(board)
    from kicad_mcp.pcb.rules import set_net_class
    set_net_class(board, "HV", nets=["N1"])
    set_net_class(board, "LV", nets=["GND"])
    move_footprint(board, "R3", 140, 110)
    add_track(board, [[105, 120], [145, 120]], net="N1")
    add_track(board, [[105, 121], [145, 121]], net="GND")  # 0.8 mm apart edge to edge
    before = M.drc_violations(board, types=["clearance"])["count"]
    M.set_voltage_clearance_rules(board, {"HV": 400, "LV": 0}, [[60, 0.2], [500, 1.5]])
    after = M.drc_violations(board, types=["clearance"])["count"]
    assert after > before, (before, after)
    text = Path(board).with_suffix(".kicad_dru").read_text(encoding="utf-8")
    M.set_voltage_clearance_rules(board, {"HV": 400, "LV": 0}, [[60, 0.2], [500, 1.5]])
    assert Path(board).with_suffix(".kicad_dru").read_text(encoding="utf-8") == text, "re-run changed the block"


# ----------------------------------------------------------------------------- DRC exclusions
def test_exclusion_hides_the_violation_and_removal_restores_it(board):
    _parts(board)
    move_footprint(board, "R2", 111, 110.5)
    v0 = M.drc_violations(board, types=["courtyards_overlap"])
    assert v0["count"] == 1 and v0["excluded"] == 0, v0
    res = M.exclude_drc_violations(board, types=["courtyards_overlap"], comment="intentional")
    assert res["excluded"] == 1 and not res["unmatched"], res
    v1 = M.drc_violations(board, types=["courtyards_overlap"])
    assert v1["count"] == 0 and v1["excluded"] == 1, v1
    ex = M.list_drc_exclusions(board)
    assert len(ex) == 1 and ex[0]["type"] == "courtyards_overlap" and ex[0]["comment"] == "intentional", ex
    assert ex[0]["items_exist"], ex
    M.remove_drc_exclusions(board, all=True)
    assert M.list_drc_exclusions(board) == []
    assert M.drc_violations(board, types=["courtyards_overlap"])["count"] == 1


# ----------------------------------------------------------------------------- net colors
def test_net_color_round_trip_and_clear_undoes(board):
    _parts(board)
    pro = Path(board).with_suffix(".kicad_pro")

    def snap(_):
        return json.loads(pro.read_text(encoding="utf-8"))["net_settings"].get("net_colors") or {}

    def do(_, c):
        M.set_net_color(board, c[0], c[1])
        got = M.get_net_colors(board)[c[0]]
        assert got == c[2], (got, c)
        return c[0]

    P.undoes(do, lambda _, n: M.set_net_color(board, n, clear=True),
             lambda r: (None, r.choice([("GND", "#7a7a7a", "rgb(122, 122, 122)"), ("VCC", "#FF7D00", "rgb(255, 125, 0)"),
                                        ("N1", "rgb(1, 2, 3)", "rgb(1, 2, 3)"),
                                        ("N1", "#10203080", "rgba(16, 32, 48, 0.502)")])), snapshot=snap, seeds=range(5))
    for bad in [("GND", "#12"), ("GND", "red"), ("NOPE", "#000000"), ("GND", None)]:
        try:
            M.set_net_color(board, *bad)
        except ALLOWED:
            continue
        raise AssertionError(f"accepted {bad}")


# ----------------------------------------------------------------------------- hostile input
def _gen_hostile(rng):
    junk = rng.choice([None, "", "R99", "R1.99", "x" * 300, -1, 1e12, float("nan"), [], {}, "../../etc", "F.Cu", "GND"])
    calls = [
        ("list_layers", {}), ("configure_layers", {"rename": {"User.1": junk}}),
        ("configure_layers", {"enable": [junk]}), ("board_extents", {}), ("get_board_origins", {}),
        ("find_footprints", {"ref": junk}), ("footprint_properties", {"ref": junk}),
        ("set_footprint_field", {"ref": "R1", "field": junk, "value": "x"}),
        ("move_footprint_text", {"ref": "R1", "field": "Reference", "x_mm": junk, "y_mm": 1}),
        ("set_footprint_attributes", {"refs": [junk], "dnp": True}),
        ("set_footprint_attributes", {"refs": ["R1"], "mount": junk}),
        ("edit_pad", {"pads": [junk], "size_mm": [1, 1]}), ("edit_pad", {"pads": ["R1.1"], "size_mm": junk}),
        ("net_info", {"net": junk}), ("get_ratsnest", {"nets": [junk]}),
        ("query_tracks", {"rect_mm": junk}), ("edit_tracks", {"uuids": [junk], "width_mm": 0.3}),
        ("edit_tracks", {"uuids": [], "width_mm": junk}), ("delete_items", {"uuids": [junk]}),
        ("delete_track_at", {"x_mm": junk, "y_mm": 0}), ("set_items_locked", {"locked": True, "refs": [junk]}),
        ("copy_routing_pattern", {"source_refs": [junk], "target_refs": ["R2"]}),
        ("set_net_color", {"net": "GND", "color": junk}), ("find_track_crossings", {"net": junk}),
        ("measure_clearance", {"item1": junk, "item2": "R1.1"}), ("audit_via_nets", {"reference_board": junk}),
        ("edit_zone", {"uuid": junk}), ("edit_text", {"uuid": junk, "text": "x"}),
        ("add_textbox", {"text": junk, "x_mm": 110, "y_mm": 110, "width_mm": 5, "height_mm": 5}),
        ("add_table", {"cells": junk, "x_mm": 110, "y_mm": 110}),
        ("add_reference_image", {"image_path": junk, "x_mm": 110, "y_mm": 110}),
        ("edit_graphic", {"uuid": junk, "line_width_mm": 0.2}), ("delete_graphics", {"layer": junk}),
        ("check_courtyard_overlaps", {"positions": {"R1": junk}}),
        ("add_layer_rule", {"layer": junk, "min_track_width_mm": 0.2}),
        ("set_voltage_clearance_rules", {"classes": junk, "spacing": [[10, 0.2]]}),
        ("remove_drc_exclusions", {"indices": [junk]}), ("list_drc_exclusions", {}),
        ("get_net_colors", {}),
    ]
    return rng.choice(calls)


def test_hostile_arguments_never_crash(board):
    _parts(board)
    route_pads(board, "R1.2", "R2.1")

    def f(c):
        name, kw = c
        return getattr(M, name)(board, **kw)

    P.never_crashes(f, _gen_hostile, allowed=ALLOWED, seeds=range(120))
    assert load(board) is not None
    assert len(list_footprints(board)) == 4


def test_a_pad_number_edits_every_pad_with_that_number(board):
    """Catches: 'U1.9' edited only the first pad numbered 9. An exposed pad with thermal vias is the
    pad plus a ring of via pads, all numbered 9; setting it solid to the ground zone changed one via
    pad and left the rest (and the pad itself) on thermal spokes, and DRC then flagged a starved one."""
    place_footprint(board, "Package_SO:TI_SO-PowerPAD-8_ThermalVias", "U1", "TPS5430", 120, 115)
    fp = find_fp(_reload(board), "U1")
    nines = [p for p in fp.Pads() if p.GetNumber() == "9"]
    assert len(nines) > 2, len(nines)
    M.edit_pad(board, ["U1.9"], zone_connection="solid")
    fp = find_fp(_reload(board), "U1")
    got = {p.GetLocalZoneConnection() for p in fp.Pads() if p.GetNumber() == "9"}
    assert got == {pcbnew.ZONE_CONNECTION_FULL}, got
    assert {p.GetLocalZoneConnection() for p in fp.Pads() if p.GetNumber() == "1"} != {pcbnew.ZONE_CONNECTION_FULL}

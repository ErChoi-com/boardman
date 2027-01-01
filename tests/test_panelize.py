"""A panel of rows x cols copies holds exactly rows*cols copies of every footprint, keeps each
copy's nets apart (Board_<n>-<net>), has one closed outline whose area lies between the boards
alone and the panel's bounding box, and passes DRC with no error the source board does not already
have. A 1x1 panel with nothing added is the source board again. Copper thieving keeps its clearance
(DRC stays clean), adds copper, and running it twice is running it once. Hostile arguments are
refused with an error, never a crash or a half-written panel.

Each case writes a board and runs kicad-cli DRC, so few seeds.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pcbnew
from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.pcb import panelize as M
from kicad_mcp.app import forget, load
from kicad_mcp.pcb.board import place_footprint, set_board_outline
from kicad_mcp.checks.cli_tools import run_drc
from kicad_mcp.design.project import create_project
from kicad_mcp.pcb.routing import add_zone, assign_net, route_pads

ALLOWED = (ValueError, KeyError, FileNotFoundError, FileExistsError, TypeError)
R0805 = "Resistor_SMD:R_0805_2012Metric"


def _source(work, name="src", rounded=False):
    """A 30 x 20 mm board: two resistors, a track, and a GND pour on B.Cu."""
    pcb = create_project(str(work / name), "src")["board"]
    set_board_outline(pcb, 100, 100, 30, 20, corner_radius_mm=2 if rounded else 0)
    place_footprint(pcb, R0805, "R1", "1k", 108, 110)
    place_footprint(pcb, R0805, "R2", "2k", 122, 110)
    assign_net(pcb, "SIG", ["R1.2", "R2.1"])
    assign_net(pcb, "GND", ["R1.1", "R2.2"])
    route_pads(pcb, "R1.2", "R2.1", width_mm=0.25)
    add_zone(pcb, "GND", "B.Cu", fill=True)
    forget()
    return pcb


def _errors(drc):
    return [d for d in drc["details"] if d["severity"] == "error"]


def _outline(path):
    forget(path)
    b = load(path)
    ps = pcbnew.SHAPE_POLY_SET()
    ok = b.GetBoardPolygonOutlines(ps, False)
    return ok, ps.OutlineCount(), ps.Area() / 1e12, b


def _gen_panel(rng):
    tabs = rng.choice(["mousebites", "mousebites", "vscore"])
    return {"rows": rng.randint(1, 3), "cols": rng.randint(1, 3), "tabs": tabs,
            "spacing_mm": rng.choice([2.0, 3.0, 4.0]), "rails_mm": rng.choice([0.0, 5.0, 7.0]),
            "rail_sides": rng.choice(["tb", "tb", "lr", "all"]),
            "fiducials": rng.random() < 0.6, "tooling_holes": rng.random() < 0.6, "rounded": rng.random() < 0.3}


def test_panel_postcondition(work):
    srcs = {r: _source(work, f"src{int(r)}", r) for r in (False, True)}
    base = {}
    for r, s in srcs.items():
        d = run_drc(s, max_items=200)
        base[r] = {"errors": _errors(d), "unconnected": d["unconnected"]}
    n = [0]

    def f(c):
        n[0] += 1
        c = dict(c)
        src = srcs[c.pop("rounded")]
        if c["tabs"] == "vscore" and src == srcs[True]:
            return P.SKIP
        out = str(work / f"panel{n[0]}" / "panel.kicad_pcb")
        res = M.panelize(src, out, **c)
        return res, out, src

    def holds(c, got):
        if got is P.SKIP:
            return True
        res, out, src = got
        copies = c["rows"] * c["cols"]
        sb = load(src)
        src_refs = sorted(fp.GetReference() for fp in sb.GetFootprints())
        src_nets = {n for n in sb.GetNetsByName().keys() if str(n)}
        ok, outlines, area, pb = _outline(out)
        boards = [fp for fp in pb.GetFootprints() if not fp.GetReference().startswith("PNL")]
        assert len(boards) == copies * len(src_refs), f"{len(boards)} footprints for {copies} copies"
        assert sorted(fp.GetReference() for fp in boards) == sorted(src_refs * copies)
        nets = {str(n) for n in pb.GetNetsByName().keys() if str(n)}
        want = {f"Board_{k + 1}-{n}" for k in range(copies) for n in src_nets}
        assert want <= nets, f"missing nets {sorted(want - nets)[:5]}"
        for fp in boards:  # every pad of a copy is on that copy's nets
            for pad in fp.Pads():
                if pad.GetNetname():
                    assert pad.GetNetname().startswith("Board_"), pad.GetNetname()
        assert ok and outlines == 1, f"outline closed={ok}, {outlines} outlines"
        src_area = _outline(src)[2]
        bb = pb.GetBoardEdgesBoundingBox()
        assert copies * src_area * 0.98 <= area <= bb.GetWidth() * bb.GetHeight() / 1e12 + 1e-6, \
            f"area {area:.1f} vs {copies} x {src_area:.1f}"
        if c["tabs"] == "mousebites" and (copies > 1 or c["rails_mm"] > 0):  # a lone board has no tabs
            assert res["mousebite_holes"] > 0
        else:
            assert res["vscore_lines"] >= (c["rows"] - 1) + (c["cols"] - 1)
        if c["fiducials"] and c["rails_mm"] > 0:
            assert res["fiducials"] == 3
        if c["tooling_holes"] and c["rails_mm"] > 0:
            assert res["tooling_holes"] == 4
        d = run_drc(out, max_items=500)
        rnd = src == next(s for k, s in srcs.items() if k)
        b0 = base[rnd]
        new = [e for e in _errors(d) if e["type"] not in {x["type"] for x in b0["errors"]}]
        assert not new, f"new DRC errors {[(e['type'], e['description'], e['at_mm']) for e in new][:5]}"
        assert len(_errors(d)) <= copies * len(b0["errors"])
        assert d["unconnected"] <= copies * b0["unconnected"], f"unconnected {d['unconnected']}"
        return True

    P.postcondition(f, _gen_panel, holds, seeds=range(10))


def test_a_pour_drawn_past_the_board_stays_on_its_own_copy(work):
    """Makers draw their pours larger than the board. On a panel each copy's ground lay over its neighbours, and the one filled first took the
    others' copper: pads that were joined on the board were open on the panel, and nothing said so."""
    pcb = create_project(str(work / "big"), "src")["board"]
    set_board_outline(pcb, 100, 100, 30, 20)
    place_footprint(pcb, R0805, "R1", "1k", 102.5, 110)
    place_footprint(pcb, R0805, "R2", "1k", 127.5, 110)
    assign_net(pcb, "GND", ["R1.1", "R1.2", "R2.1", "R2.2"])
    add_zone(pcb, "GND", "F.Cu", polygon_mm=[[85, 90], [145, 90], [145, 130], [85, 130]], fill=True)
    Path(pcb).with_suffix(".kicad_dru").write_text("(version 1)\n(rule g (condition \"A.NetName == 'GND' && inDiffPair('/D')\") (constraint clearance (min 0.3mm)))\n",
                                                   encoding="utf-8")
    forget()
    area = lambda f: [round(z.GetFilledArea() / 1e12, 1) for z in load(f).Zones()]  # noqa: E731
    one = area(pcb)
    out = str(work / "big.kicad_pcb")
    M.panelize(pcb, out, rows=2, cols=2)
    forget()
    assert all(abs(a - one[0]) < 0.03 * one[0] for a in area(out)) and len(area(out)) == 4, (one, area(out))
    assert run_drc(out)["unconnected"] == 0
    rules = Path(out).with_suffix(".kicad_dru").read_text(encoding="utf-8")
    assert "A.NetName == 'Board_*-GND'" in rules and "inDiffPair('Board_*-/D')" in rules, rules


def test_parts_that_reach_onto_the_next_copy_are_told(work):
    """A maker's adapter has two connectors that stand out over its edge: in a panel they lay on the next board's parts, and over the
    mouse bites, and the answer said nothing. The spacing it gives must be enough, and the least in half millimetres that is."""
    pcb = _source(work)
    b = load(pcb)
    b.FindFootprintByReference("R2").SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(130.4), pcbnew.FromMM(106)))      # over the right edge at 130
    b.FindFootprintByReference("R1").SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(101.8), pcbnew.FromMM(106)))      # just inside the left one
    b.Save(pcb)
    forget()

    def told(spacing, cols=2):
        out = str(work / f"p{spacing}_{cols}.kicad_pcb")
        said = M.panelize(pcb, out, rows=1, cols=cols, spacing_mm=spacing, rails_mm=0, overwrite=True)["notes"]
        drc = run_drc(out, max_items=500)["details"]
        return [n for n in said if "onto the copy" in n], sum(d["type"] == "courtyards_overlap" for d in drc)

    said, overlaps = told(0.5)
    assert overlaps and len(said) == 1 and said[0].startswith("R2 over R1:"), (said, overlaps)
    enough = float(re.search(r"spacing_mm ([\d.]+) clears", said[0])[1])
    assert told(enough) == ([], 0) and told(enough - 0.5)[1] and told(enough - 0.5)[0], enough
    assert told(0.5, cols=1)[0] == []


def test_the_parts_over_the_mouse_bites_are_named(work):
    pcb = _source(work)
    b = load(pcb)
    b.FindFootprintByReference("R2").SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(129), pcbnew.FromMM(110)))         # at the tab in the middle of the edge
    b.Save(pcb)
    forget()
    notes = M.panelize(pcb, str(work / "m.kicad_pcb"), rows=1, cols=2, rails_mm=0)["notes"]
    assert any(n.startswith("R2 over the mouse bites") for n in notes), notes


def test_single_copy_is_the_source(work):
    """1x1, no rails, no extras: same footprints at the same place, same outline area."""
    src = _source(work, rounded=True)

    def f(_):
        out = str(work / "one" / "one.kicad_pcb")
        M.panelize(src, out, rows=1, cols=1, rails_mm=0, fiducials=False, tooling_holes=False, overwrite=True)
        ok, n, area, b = _outline(out)
        return (n, round(area, 1), sorted((fp.GetReference(), round(fp.GetPosition().x / 1e6, 3),
                                           round(fp.GetPosition().y / 1e6, 3)) for fp in b.GetFootprints()))

    def ref(_):
        ok, n, area, b = _outline(src)
        return (n, round(area, 1), sorted((fp.GetReference(), round(fp.GetPosition().x / 1e6, 3),
                                           round(fp.GetPosition().y / 1e6, 3)) for fp in b.GetFootprints()))

    P.matches_reference(f, ref, lambda rng: 0, seeds=range(1))


def test_thieving_clean_and_idempotent(work):
    def gen(rng):
        return {"pattern": rng.choice(["dots", "hatch"]), "clearance_mm": rng.choice([0.5, 1.0, 1.5]),
                "edge_clearance_mm": rng.choice([0.5, 1.0, 2.0]), "layers": rng.choice([["F.Cu"], ["F.Cu", "B.Cu"]])}

    n = [0]

    def system(rng):
        n[0] += 1
        pcb = _source(work, f"th{n[0]}")
        return {"pcb": pcb, "unconnected": run_drc(pcb)["unconnected"], **gen(rng)}

    def act(s):
        kw = {k: v for k, v in s.items() if k not in ("pcb", "unconnected")}
        r = M.add_copper_thieving(s["pcb"], **kw)
        assert r["copper_area_mm2"] > 0, r
        return {k: r[k] for k in ("items", "layers")}

    def observe(s):
        forget(s["pcb"])
        b = load(s["pcb"])
        d = run_drc(s["pcb"], max_items=100)
        errs = _errors(d)
        assert not errs, f"DRC after thieving: {[(e['type'], e['description'], e['at_mm']) for e in errs][:4]}"
        assert d["unconnected"] <= s["unconnected"], "thieving must not break a connection"
        return (len(list(b.Zones())), len(list(b.GetDrawings())))

    P.idempotent_in_place(act, system, observe=observe, seeds=range(4))


def _gen_hostile(rng):
    v = lambda: rng.choice([0, -1, 1, 2, 1000, 1e9, float("nan"), None, "2", True, 2.5])  # noqa: E731
    which = rng.choice(["panel", "panel", "thief"])
    if which == "panel":
        return ("panel", dict(rows=v(), cols=v(), spacing_mm=v(), rails_mm=v(),
                              tabs=rng.choice(["mousebites", "vscore", "none", "", None, 5]),
                              tab_width_mm=v(), mousebite_drill_mm=v(), mousebite_pitch_mm=v(),
                              out=rng.choice(["ok", "same", "txt", "missing_src"])))
    return ("thief", dict(pattern=rng.choice(["dots", "hatch", "zigzag", None]), clearance_mm=v(),
                          edge_clearance_mm=v(), dot_mm=v(), pitch_mm=v(),
                          layers=rng.choice([["F.Cu"], ["Edge.Cuts"], ["Nope"], [], "F.Cu", None])))


def test_every_board_of_a_panel_keeps_its_net_classes(work):
    """A class given to a net by itself and one given by a pattern hold on every copy: read with KiCad's own rules from
    the panel's project. Catches: the last (or first) copy left out, a pattern that no longer meets the renamed nets."""
    from kicad_mcp.pcb.rules import set_net_class
    src = _source(work, "classes")
    set_net_class(src, "Power", track_width_mm=0.8, nets=["GND"])
    set_net_class(src, "Fast", track_width_mm=0.35, patterns=["SI*"])
    pro = Path(src).with_suffix(".kicad_pro")       # GND as KiCad writes a class that comes from the schematic
    data = json.loads(pro.read_text(encoding="utf-8"))
    ns = data["net_settings"]
    ns["netclass_patterns"] = [p for p in ns["netclass_patterns"] if p["pattern"] != "GND"]
    ns["netclass_assignments"] = {"GND": ["Power"]}
    pro.write_text(json.dumps(data), encoding="utf-8")
    forget(src)
    for rows, cols in ((1, 1), (1, 2), (2, 3)):
        out = str(work / f"p{rows}{cols}" / "panel.kicad_pcb")
        M.panelize(src, out, rows=rows, cols=cols, overwrite=True)
        forget(out)
        b = load(out)
        net_of = b.GetDesignSettings().m_NetSettings.GetEffectiveNetClass
        nets = [str(n) for n in b.GetNetsByName() if str(n)]
        of = {n: net_of(n) for n in nets if n.endswith(("GND", "SIG"))}
        assert len(of) == 2 * rows * cols, nets
        for n, c in of.items():
            want = ("Power", 800_000) if n.endswith("GND") else ("Fast", 350_000)
            assert (want[0] in c.GetName(), c.GetTrackWidth()) == (True, want[1]), (n, c.GetName(), c.GetTrackWidth())


def test_hostile_input_never_crashes(work):
    src = _source(work)
    k = [0]

    def f(case):
        kind, kw = case
        kw = dict(kw)
        k[0] += 1
        if kind == "thief":
            return M.add_copper_thieving(src, **kw)
        o = kw.pop("out")
        out = {"ok": str(work / f"h{k[0]}" / "p.kicad_pcb"), "same": src, "txt": str(work / "p.txt"),
               "missing_src": str(work / f"m{k[0]}" / "p.kicad_pcb")}[o]
        return M.panelize(src if o != "missing_src" else str(work / "nope.kicad_pcb"), out, **kw)

    P.never_crashes(f, _gen_hostile, allowed=ALLOWED, seeds=range(25))
    forget()
    b = load(src)  # the source board survived all of that untouched
    assert len(list(b.GetFootprints())) == 2


def test_a_board_with_groups_is_panelled(work):
    """Catches the server's end on a board whose drawings are grouped: what was deleted stayed in its group, and the group was asked for it."""
    b = pcbnew.LoadBoard(_source(work))
    g = pcbnew.PCB_GROUP(b)
    b.Add(g)
    for x in (b.GetFootprints()[0], *(t for t in b.GetDrawings())):
        g.AddItem(x)
    pcb = str(work / "grouped.kicad_pcb")
    pcbnew.SaveBoard(pcb, b)
    first = b.GetFootprints()[0]
    b.Delete(b.GetFootprints()[1])
    b.Delete(g)
    assert first.GetParentGroup() is None
    forget(pcb)
    out = str(work / "panel.kicad_pcb")
    M.panelize(pcb, out, rows=1, cols=2)
    assert len(pcbnew.LoadBoard(out).GetFootprints()) >= 2 * len(pcbnew.LoadBoard(pcb).GetFootprints())

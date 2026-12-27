"""Board outlines of every shape close and have the area their geometry says; a cutout inside adds
exactly one hole; a DXF outline imports to the same board as drawing it directly; an SVG ring logo
keeps its hole; a dimension measures the distance between its points; and hostile input is refused
with a ValueError, never a crash or a broken board.

Filled from tests/TEMPLATE_test.py with DiscordBot's property templates (quality/properties.py).
"""
from __future__ import annotations

import math

import pcbnew
from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.pcb import board_shapes as BS
from kicad_mcp.app import forget, load
from kicad_mcp.checks.cli_tools import run_drc

CX, CY = 150.0, 150.0


def _area_poly(pts):
    return abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]))) / 2


def _gen_outline(rng):
    kind = rng.choice(["rect", "rounded", "obround", "circle", "polygon"])
    w, h = rng.uniform(15, 80), rng.uniform(15, 80)
    if kind == "rect":
        return {"shape": "rect", "kw": dict(x_mm=CX - w / 2, y_mm=CY - h / 2, width_mm=w, height_mm=h),
                "area": w * h, "inner": min(w, h) / 2}
    if kind == "rounded":
        r = rng.uniform(0.5, min(w, h) / 2)
        return {"shape": "rect", "kw": dict(x_mm=CX - w / 2, y_mm=CY - h / 2, width_mm=w, height_mm=h,
                                            corner_radius_mm=r),
                "area": w * h - (4 - math.pi) * r * r, "inner": min(w, h) / 2}
    if kind == "obround":
        r = min(w, h) / 2
        return {"shape": "obround", "kw": dict(x_mm=CX - w / 2, y_mm=CY - h / 2, width_mm=w, height_mm=h),
                "area": w * h - (4 - math.pi) * r * r, "inner": r}
    if kind == "circle":
        r = rng.uniform(8, 40)
        return {"shape": "circle", "kw": dict(x_mm=CX, y_mm=CY, radius_mm=r), "area": math.pi * r * r, "inner": r}
    n = rng.randint(6, 12)
    radii = [rng.uniform(10, 35) for _ in range(n)]
    pts = [(CX + r * math.cos(2 * math.pi * i / n), CY + r * math.sin(2 * math.pi * i / n)) for i, r in enumerate(radii)]
    return {"shape": "polygon", "kw": dict(points_mm=[list(p) for p in pts]), "area": _area_poly(pts),
            "inner": min(radii) * math.cos(math.pi / n)}


def _gen_case(rng):
    c = _gen_outline(rng)
    rc = c["inner"] * rng.uniform(0.1, 0.4)
    c["cut"] = rng.choice([
        {"shape": "circle", "kw": dict(x_mm=CX, y_mm=CY, radius_mm=rc), "area": math.pi * rc * rc},
        {"shape": "rect", "kw": dict(x_mm=CX - rc / 2, y_mm=CY - rc / 2, width_mm=rc, height_mm=rc), "area": rc * rc},
    ])
    return c


def _close(a, b, rel=0.01, abs_=0.05):
    return abs(a - b) <= max(abs_, rel * b)


def test_outline_and_cutout_postcondition(board):
    def run(c):
        forget(board)
        r = BS.set_board_shape(board, c["shape"], **c["kw"])
        cut = BS.add_board_cutout(board, c["cut"]["shape"], **c["cut"]["kw"])
        return r, cut

    def holds(c, out):
        r, cut = out
        assert r["closed"] and r["outlines"] == 1, f"outline not closed: {r}"
        assert _close(r["area_mm2"], c["area"]), f"area {r['area_mm2']} != {c['area']:.2f}"
        assert cut["closed"] and cut["holes"] == 1, f"cutout not a hole: {cut}"
        assert _close(cut["area_mm2"], c["area"] - c["cut"]["area"]), \
            f"area with cutout {cut['area_mm2']} != {c['area'] - c['cut']['area']:.2f}"
        return True

    P.postcondition(run, _gen_case, holds, seeds=range(60))


def test_drc_sees_a_clean_outline(board):
    # DRC is slow: a few seeds, one of each kind, checks KiCad itself has no complaint about the edges
    def check(c):
        BS.set_board_shape(board, c["shape"], **c["kw"])
        BS.add_board_cutout(board, c["cut"]["shape"], **c["cut"]["kw"])
        drc = run_drc(board, max_items=20)
        bad = [d for d in drc["details"] if "edge" in d.get("type", "") or "outline" in d.get("type", "")]
        assert not bad, f"DRC outline errors {bad}"

    P.for_all(_gen_case, check, seeds=range(5))


def _dxf(entities: list[str]) -> str:
    return "0\nSECTION\n2\nENTITIES\n" + "".join(entities) + "0\nENDSEC\n0\nEOF\n"


def _lw(pts_bulges, closed=True):
    s = f"0\nLWPOLYLINE\n8\n0\n90\n{len(pts_bulges)}\n70\n{1 if closed else 0}\n"
    for (x, y), bl in pts_bulges:
        s += f"10\n{x}\n20\n{y}\n" + (f"42\n{bl}\n" if bl else "")
    return s


def _gen_dxf(rng):
    w, h, r = rng.uniform(20, 60), rng.uniform(20, 60), 0.0
    r = rng.choice([0.0, rng.uniform(1, min(w, h) / 3)])
    k = math.tan(math.pi / 8)  # bulge of a 90 degree arc
    if r:
        pb = [((r, 0), 0), ((w - r, 0), k), ((w, r), 0), ((w, h - r), k), ((w - r, h), 0), ((r, h), k),
              ((0, h - r), 0), ((0, r), k)]
    else:
        pb = [((0, 0), 0), ((w, 0), 0), ((w, h), 0), ((0, h), 0)]
    hole = rng.uniform(1, min(w, h) / 5)
    ents = [_lw(pb), f"0\nCIRCLE\n8\n0\n10\n{w / 2}\n20\n{h / 2}\n40\n{hole}\n"]
    if rng.random() < 0.5:  # the same outline written as LINE + ARC entities instead
        ents = []
        for i in range(len(pb)):
            (x1, y1), bl = pb[i]
            (x2, y2), _ = pb[(i + 1) % len(pb)]
            if bl:
                cx, cy = (x1 if abs(x1 - r) < 1e-9 or abs(x1 - (w - r)) < 1e-9 else x2), 0
                # corner arc centres
                cx = r if min(x1, x2) < w / 2 else w - r
                cy = r if min(y1, y2) < h / 2 else h - r
                a0 = math.degrees(math.atan2(y1 - cy, x1 - cx)) % 360
                a1 = math.degrees(math.atan2(y2 - cy, x2 - cx)) % 360
                ents.append(f"0\nARC\n8\n0\n10\n{cx}\n20\n{cy}\n40\n{r}\n50\n{a0}\n51\n{a1}\n")
            else:
                ents.append(f"0\nLINE\n8\n0\n10\n{x1}\n20\n{y1}\n11\n{x2}\n21\n{y2}\n")
        ents.append(f"0\nCIRCLE\n8\n0\n10\n{w / 2}\n20\n{h / 2}\n40\n{hole}\n")
    return {"text": _dxf(ents), "area": w * h - (4 - math.pi) * r * r - math.pi * hole * hole, "w": w, "h": h}


def test_dxf_outline_matches_its_geometry(board, work):
    n = [0]

    def run(c):
        n[0] += 1
        p = work / f"o{n[0]}.dxf"
        p.write_text(c["text"])
        return BS.import_dxf_outline(board, str(p), offset_x_mm=100, offset_y_mm=200)

    def holds(c, r):
        assert r["closed"] and r["holes"] == 1, f"not closed with one hole: {r}"
        assert _close(r["area_mm2"], c["area"]), f"area {r['area_mm2']} != {c['area']:.2f}"
        l, t, rr, b = r["bbox_mm"]
        assert _close(rr - l, c["w"]) and _close(b - t, c["h"]) and abs(b - 200) < 0.1, f"bbox {r['bbox_mm']}"
        return True

    P.postcondition(run, _gen_dxf, holds, seeds=range(40))


def _filled_at(board_path, layer, x, y):
    b = load(board_path)
    p = pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y))
    return any(d.GetLayer() == layer and isinstance(d, pcbnew.PCB_SHAPE) and d.IsSolidFill()
               and d.GetShape() == pcbnew.SHAPE_T_POLY and d.GetPolyShape().Contains(p)
               for d in b.GetDrawings())


def _gen_ring(rng):
    ro = rng.uniform(5, 20)
    ri = ro * rng.uniform(0.3, 0.7)
    return {"ro": ro, "ri": ri, "evenodd": rng.random() < 0.5, "w": rng.uniform(5, 30),
            "dot": ri * rng.uniform(0.2, 0.5) if rng.random() < 0.5 else 0}


def test_svg_ring_keeps_its_hole(board, work):
    n = [0]

    def run(c):
        n[0] += 1
        ro, ri = c["ro"], c["ri"]
        # outer circle clockwise, inner anticlockwise: a hole under both nonzero and evenodd rules
        d = (f"M {50 - ro} 50 A {ro} {ro} 0 1 1 {50 + ro} 50 A {ro} {ro} 0 1 1 {50 - ro} 50 Z "
             f"M {50 - ri} 50 A {ri} {ri} 0 1 0 {50 + ri} 50 A {ri} {ri} 0 1 0 {50 - ri} 50 Z")
        if c["dot"]:  # an island in the hole, like the dot of a target: depth 2, filled again
            rd = c["dot"]
            d += (f" M {50 - rd} 50 A {rd} {rd} 0 1 1 {50 + rd} 50 A {rd} {rd} 0 1 1 {50 - rd} 50 Z")
        rule = ' fill-rule="evenodd"' if c["evenodd"] else ""
        svg = work / f"ring{n[0]}.svg"
        svg.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{50 - ro} {50 - ro} {2 * ro} {2 * ro}">'
                       f'<path d="{d}"{rule}/></svg>')
        out = BS.import_svg_logo(board, str(svg), 110, 110, c["w"])
        return out

    def holds(c, out):
        s = c["w"] / (2 * c["ro"])  # mm per svg unit
        cx = cy = 110 + c["w"] / 2
        mid = (c["ri"] + c["ro"]) / 2 * s
        assert _filled_at(board, pcbnew.F_SilkS, cx + mid, cy), f"ring body not filled: {out}"
        if c["dot"]:
            assert _filled_at(board, pcbnew.F_SilkS, cx, cy), f"island in the hole is missing: {out}"
            gap = (c["dot"] + c["ri"]) / 2 * s
            assert not _filled_at(board, pcbnew.F_SilkS, cx + gap, cy), f"ring hole was filled in: {out}"
        else:
            assert not _filled_at(board, pcbnew.F_SilkS, cx, cy), f"ring hole was filled in: {out}"
        # the saved file must load again from disk (a bad layer name once made LoadBoard hang)
        forget(board)
        assert any(d.GetLayer() == pcbnew.F_SilkS for d in load(board).GetDrawings())
        # and each case starts clean
        b = load(board)
        for d in list(b.GetDrawings()):
            if d.GetLayer() == pcbnew.F_SilkS:
                b.Delete(d)
        return True

    P.postcondition(run, _gen_ring, holds, seeds=range(20))


def test_dimension_measures_distance(board):
    def gen(rng):
        a = [rng.uniform(100, 150), rng.uniform(100, 140)]
        return {"a": a, "b": [a[0] + rng.uniform(-40, 40), a[1] + rng.uniform(-40, 40)]}

    def holds(c, r):
        want = math.dist(c["a"], c["b"])
        assert abs(r["measured_mm"] - want) < 0.01, f"measured {r['measured_mm']} != {want:.3f}"
        d = next(x for x in load(board).GetDrawings() if x.m_Uuid.AsString() == r["uuid"])
        assert "in" not in d.GetText() and abs(float(d.GetText().split()[0]) - want) < 0.01,             f"dimension reads {d.GetText()!r}, want {want:.2f} mm"
        return True

    P.postcondition(lambda c: BS.add_dimension(board, "aligned", [c["a"], c["b"]]), gen, holds, seeds=range(30),
                    min_cases=25)


def test_hostile_shapes_refused(board, work):
    (work / "empty.dxf").write_text("0\nEOF\n")
    (work / "junk.dxf").write_text("hello\nworld\n\x00\n")
    bad = [
        lambda: BS.set_board_shape(board, "hexagon", x_mm=1, y_mm=1, width_mm=1, height_mm=1),
        lambda: BS.set_board_shape(board, "rect", x_mm=1, y_mm=1, width_mm=-5, height_mm=1),
        lambda: BS.set_board_shape(board, "rect", x_mm=1e7, y_mm=1, width_mm=5, height_mm=1),
        lambda: BS.set_board_shape(board, "circle", x_mm=1, y_mm=1, radius_mm=0),
        lambda: BS.set_board_shape(board, "circle", x_mm=float("nan"), y_mm=1, radius_mm=3),
        lambda: BS.set_board_shape(board, "polygon", points_mm=[[0, 0], [1, 1]]),
        lambda: BS.set_board_shape(board, "rect"),
        lambda: BS.add_board_cutout(board, "circle", x_mm=0, y_mm=0, radius_mm=3),     # outside the board
        lambda: BS.add_board_cutout(board, "circle", x_mm=100, y_mm=100, radius_mm=3),  # crosses the edge
        lambda: BS.import_dxf_outline(board, str(work / "empty.dxf")),
        lambda: BS.import_dxf_outline(board, str(work / "junk.dxf")),
        lambda: BS.import_dxf_outline(board, str(work / "missing.dxf")),
        lambda: BS.import_dxf_outline(board, str(work / "empty.dxf"), scale=0),
        lambda: BS.add_graphic(board, "line", points_mm=[[0, 0]]),
        lambda: BS.add_graphic(board, "arc", points_mm=[[0, 0], [1, 1]]),
        lambda: BS.add_graphic(board, "rect", layer="No.Such.Layer", x_mm=1, y_mm=1, width_mm=1, height_mm=1),
        lambda: BS.add_dimension(board, "spiral", [[0, 0], [1, 1]]),
        lambda: BS.add_dimension(board, "aligned", [[0, 0]]),
        lambda: BS.delete_graphic(board, "not-a-uuid"),
        lambda: BS.import_svg_logo(board, str(work / "missing.svg"), 0, 0, 10),
        lambda: BS.import_board(str(work / "missing.brd"), str(work / "x.kicad_pcb")),
        lambda: BS.import_board(str(work / "empty.dxf"), str(work / "x.txt")),
    ]
    P.never_crashes(lambda f: f(), lambda rng: rng.choice(bad),
                    allowed=(ValueError, KeyError, FileNotFoundError, RuntimeError), seeds=range(80))
    # after all that the board still loads and its original outline is intact
    forget(board)
    assert BS._outline_check(load(board))["closed"]

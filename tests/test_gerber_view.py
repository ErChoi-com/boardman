"""Reading back the Gerber and Excellon files KiCad writes gives the board they came from: the
Edge.Cuts outline's extents are the board outline (rectangles, rounded corners and circles, with Y
flipped as Gerber has it), the drill file holds every via and pad hole by diameter and plating,
the copper layers flash one pad per pad and via, every file's layer is named right with or without
X2 attributes, a render puts copper, holes and background where they are, and
compare_gerbers_to_board reports nothing for the board as exported but names the outline, the
drills or the layer count once the board is changed. Hand-written files cover what KiCad never
writes (inch units, trailing-zero omission, single-quadrant arcs, clear polarity, step and repeat,
aperture macros, Excellon slots and route mode). Hostile input raises ValueError or
FileNotFoundError, never anything else.

Boards are exported with kicad-cli (slow): few seeds, and each seed's export is cached for the run.
"""
from __future__ import annotations

import atexit
import math
import random
import shutil
import tempfile
from pathlib import Path

import pcbnew
from PIL import Image
from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.output import gerber_view as G
from kicad_mcp.app import forget, load, mm, save

ALLOWED = (ValueError, FileNotFoundError, TypeError)
TOL = 1e-3  # mm: KiCad writes 4.6 format, the board stores nm
_BOARDS: dict = {}
BOARD_SEEDS = range(4)


# ----------------------------------------------------------------------------- generated boards
def _make_board(seed: int, d: Path) -> dict:
    """A board drawn from seed: rectangle, rounded rectangle or circle outline, a THT header, SMD
    parts, vias of two drills, NPTH mounting holes, a track; exported to gerbers and drill files."""
    from kicad_mcp.pcb.board import add_mounting_holes, place_footprint, set_board_outline
    from kicad_mcp.output.exports import export_fabrication
    from kicad_mcp.design.project import create_project
    from kicad_mcp.pcb.routing import add_track, add_via
    rng = random.Random(seed)
    p = create_project(str(d), f"g{seed}")
    b = p["board"]
    x0, y0 = rng.choice([0, 50, 100.5]), rng.choice([0, 30, 80.25])
    w, h = rng.uniform(40, 70), rng.uniform(35, 55)
    shape = ["rect", "round", "circle", "round"][seed % 4]
    if shape == "circle":
        brd = load(b)
        c = pcbnew.PCB_SHAPE(brd)
        c.SetShape(pcbnew.SHAPE_T_CIRCLE)
        c.SetLayer(pcbnew.Edge_Cuts)
        r = min(w, h) / 2 + 10
        cx, cy = x0 + r, y0 + r
        c.SetCenter(pcbnew.VECTOR2I(pcbnew.FromMM(cx), pcbnew.FromMM(cy)))
        c.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(cx + r), pcbnew.FromMM(cy)))
        c.SetWidth(pcbnew.FromMM(0.1))
        brd.Add(c)
        save(brd, b)
        forget()
        ix0, iy0, iw, ih = cx - r * 0.6, cy - r * 0.6, r * 1.2, r * 1.2
    else:
        set_board_outline(b, x0, y0, w, h, rng.choice([1, 2.5, 4]) if shape == "round" else 0)
        ix0, iy0, iw, ih = x0 + 5, y0 + 5, w - 10, h - 10
    place_footprint(b, rng.choice(["Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical",
                                   "Connector_PinHeader_2.54mm:PinHeader_2x02_P2.54mm_Vertical"]),
                    "J1", "J", ix0 + 2, iy0 + 2)
    nsmd = rng.randint(1, 3)
    for i in range(nsmd):
        place_footprint(b, rng.choice(["Resistor_SMD:R_0805_2012Metric", "Capacitor_SMD:C_0603_1608Metric"]),
                        f"R{i + 1}", "x", ix0 + iw * 0.6, iy0 + 3 + i * 4, rng.choice([0, 90]))
    vias = []
    for i in range(rng.randint(1, 5)):
        vx, vy = ix0 + iw * 0.3 + i * 2.5, iy0 + ih * 0.7
        drill = rng.choice([0.3, 0.4])
        add_via(b, vx, vy, "N1", size_mm=drill + 0.6, drill_mm=drill)
        vias.append((vx, vy, drill))
    add_track(b, [[vias[0][0], vias[0][1]], [vias[0][0] + 3, vias[0][1] - 3]], 0.25, layer="F.Cu", net="N1")
    holes = [[ix0 + iw - 2, iy0 + ih - 2]][: max(rng.randint(0, 1), seed % 2)]      # no seed in use drew one by luck
    if holes:
        add_mounting_holes(b, holes)
    forget()
    g = export_fabrication(b, "gerbers", str(d / "gerbers"))
    dr = export_fabrication(b, "drill", str(d / "drill"))
    forget()
    return {"board": b, "gerbers": g["dir"], "drill": dr["dir"], "shape": shape, "vias": vias}


def _board(seed: int, work: Path) -> dict:
    """A copy of seed's exported board in this test's folder."""
    if seed not in _BOARDS:
        d = Path(tempfile.mkdtemp(prefix=f"kicad_gerber_{seed}_"))
        atexit.register(shutil.rmtree, d, True)
        _BOARDS[seed] = (d, _make_board(seed, d / "b"))
    src, info = _BOARDS[seed]
    dst = Path(tempfile.mkdtemp(prefix=f"b{seed}_", dir=work)) / "b"
    shutil.copytree(src / "b", dst)
    forget()
    rel = {k: str(dst / Path(v).relative_to(src / "b")) if isinstance(v, str) and Path(v).is_absolute() else v
           for k, v in info.items()}
    return rel


def _outline(board_path: str) -> list[float]:
    """The board outline as Gerber sees it: [x0, y0, x1, y1] with Y flipped."""
    forget(board_path)      # the drawings themselves: the outline KiCad makes of them has corners where they have arcs
    at = [(d.GetBoundingBox(), d.GetWidth() / 2) for d in load(board_path).GetDrawings() if d.GetLayer() == pcbnew.Edge_Cuts]
    return [mm(min(b.GetLeft() + w for b, w in at)), -mm(max(b.GetBottom() - w for b, w in at)),
            mm(max(b.GetRight() - w for b, w in at)), -mm(min(b.GetTop() + w for b, w in at))]


def _holes(board_path: str) -> dict:
    """{(diameter mm, plated): count} for every via and pad hole on the board."""
    forget(board_path)
    out: dict = {}
    b = load(board_path)
    for t in b.GetTracks():
        if t.GetClass() == "PCB_VIA":
            k = (round(mm(t.GetDrillValue()), 3), True)
            out[k] = out.get(k, 0) + 1
    for fp in b.GetFootprints():
        for p in fp.Pads():
            ds = p.GetDrillSize()
            if ds.x > 0:
                k = (round(mm(min(ds.x, ds.y)), 3), p.GetAttribute() != pcbnew.PAD_ATTRIB_NPTH)
                out[k] = out.get(k, 0) + 1
    return out


def _by_layer(info: dict) -> dict:
    return {f["layer"]: f for f in info["files"] if f["kind"] == "gerber"}


def _drills(info: dict) -> dict:
    got: dict = {}
    for f in info["files"]:
        if f["kind"] != "drill":
            continue
        for dia, c in f["by_d"].items():
            for plated, n in ((True, c["pth"]), (False, c["npth"])):
                if n:
                    k = (round(float(dia), 3), plated)
                    got[k] = got.get(k, 0) + n
    return got


def _close(a, b, tol=TOL):
    return all(abs(x - y) <= tol for x, y in zip(a, b)) and len(a) == len(b)


# ----------------------------------------------------------------------------- KiCad round trip
def test_outline_extents_are_the_board_outline(work):
    """Edge.Cuts centreline extents == the board outline with Y negated. Catches: the 4.6 format
    read as 4.5 (or decimals dropped), Y not kept as written, arcs taken by their end points only
    (a circle outline from KiCad is drawn as arcs whose ends do not reach the extremes)."""
    def f(seed):
        info = G.gerber_info(_board(seed, work)["gerbers"])
        return _by_layer(info)["Edge.Cuts"]["path_ext"]

    def holds(seed, ext):
        want = _outline(_board(seed, work)["board"])
        assert _close(ext, want, TOL), f"Edge.Cuts extents {ext}, board outline {want}"

    P.postcondition(f, lambda rng: rng.randrange(10 ** 6), holds, seeds=BOARD_SEEDS)     # boards of its own, new with every offset


def test_drill_file_holds_every_hole(work):
    """Holes by (diameter, plated) == the board's vias and pad holes. Catches: tools mixed up
    (holes counted under the previous tool), the NPTH mounting hole counted as plated, X2 plating
    comments ignored, a hole line missed (one with only X or only Y)."""
    def f(seed):
        bd = _board(seed, work)
        return _drills(G.gerber_info(bd["drill"]))

    def holds(seed, got):
        want = _holes(_board(seed, work)["board"])
        assert got == want, f"drill files {got}, board {want}"
        assert seed % 2 == 0 or any(not plated for _, plated in got), "a board with a mounting hole"

    P.postcondition(f, lambda rng: rng.choice(list(BOARD_SEEDS)), holds, seeds=BOARD_SEEDS)


def test_copper_flashes_every_pad_and_via(work):
    """F.Cu flashes == pads on F.Cu + vias, and it has at least the one track draw; the
    Edge.Cuts file has draws and no flashes. Catches: D03 counted as a draw or D01 as a flash, a
    modal D code (a coordinate with no D code repeats the last one) not followed, D codes >= 10
    taken as operations."""
    def f(seed):
        bd = _board(seed, work)
        return _by_layer(G.gerber_info(bd["gerbers"])), bd

    def holds(seed, out):
        layers, bd = out
        forget(bd["board"])
        b = load(bd["board"])
        bare = lambda p: p.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH and p.GetSize().x <= p.GetDrillSize().x       # a mounting hole: no copper
        pads = sum(1 for fp in b.GetFootprints() for p in fp.Pads() if p.IsOnLayer(pcbnew.F_Cu) and not bare(p))
        vias = sum(1 for t in b.GetTracks() if t.GetClass() == "PCB_VIA")
        cu = layers["F.Cu"]
        assert cu["flashes"] == pads + vias, f"F.Cu flashes {cu['flashes']}, pads {pads} + vias {vias}"
        assert cu["draws"] >= 1, "the track is missing"
        assert layers["Edge.Cuts"]["flashes"] == 0 and layers["Edge.Cuts"]["draws"] >= 1

    P.postcondition(f, lambda rng: rng.choice(list(BOARD_SEEDS)), holds, seeds=BOARD_SEEDS)


def test_layers_named_with_and_without_x2(work):
    """Every KiCad gerber's layer is the one in its file name ('g0-F_Cu.gtl' is F.Cu), read from
    the X2 FileFunction, and again from the name alone after X2 is stripped. Catches: inner/bottom
    copper numbering wrong (L2,Bot is B.Cu), Legend/Soldermask/Paste mapped to the wrong side, no
    fallback when X2 is missing."""
    def f(case):
        seed, strip = case
        bd = _board(seed, work)
        d = Path(bd["gerbers"])
        if strip:
            out = work / f"nox2_{seed}"
            out.mkdir(exist_ok=True)
            for g in d.iterdir():
                if g.suffix == ".gbrjob":
                    continue
                lines = [ln for ln in g.read_text(encoding="ascii").splitlines()
                         if not ln.startswith(("%TF", "%TA", "%TO", "%TD"))]
                (out / g.name).write_text("\n".join(lines) + "\n", encoding="ascii")
            d = out
        return G.gerber_info(str(d))

    def holds(case, info):
        named = 0
        for e in info["files"]:
            stem = Path(e["file"]).stem.split("-", 1)[1]
            want = stem.replace("_", ".").replace("Silkscreen", "SilkS").replace("Courtyard", "CrtYd") \
                .replace("Adhesive", "Adhes").replace("User.Drawings", "Dwgs.User") \
                .replace("User.Comments", "Cmts.User").replace("User.Eco1", "Eco1.User") \
                .replace("User.Eco2", "Eco2.User").replace("Edge.Cuts", "Edge.Cuts")
            if want in ("F.Cu", "B.Cu", "F.Mask", "B.Mask", "F.Paste", "B.Paste", "F.SilkS", "B.SilkS",
                        "Edge.Cuts", "F.Fab", "B.Fab", "F.CrtYd", "B.CrtYd"):
                assert e["layer"] == want, f"{e['file']} named {e['layer']}, expected {want}"
                named += 1
        assert named >= 9, f"only {named} layers recognised"

    P.postcondition(f, lambda rng: (rng.choice(list(BOARD_SEEDS)), rng.random() < 0.5), holds, seeds=range(4))


def test_render_puts_things_where_they_are(work):
    """A render of the board: the pixel at a via's annular ring is copper, at a via's hole is the
    hole colour, just outside the outline is background, and the image is the gerber extents at
    the dpi asked. With only Edge.Cuts asked for, no copper colour appears. Catches: Y not flipped
    in the raster, dpi ignored, holes not drawn, the layers filter ignored."""
    def f(case):
        seed, dpi = case
        bd = _board(seed, work)
        out = work / f"r{seed}_{dpi}.png"
        res = G.render_gerbers([bd["gerbers"], bd["drill"]], str(out), dpi=dpi)
        return bd, res

    def holds(case, out):
        seed, dpi = case
        bd, res = out
        im = Image.open(res["png"]).convert("RGB")
        x0, y0, x1, y1 = res["ext"]
        s = dpi / 25.4
        assert abs(im.width - (x1 - x0) * s) <= 2 and abs(im.height - (y1 - y0) * s) <= 2, (im.size, res)

        def px(x, y):  # board coords (Y down) -> pixel
            return im.getpixel((int((x - x0) * s), int((y1 - (-y)) * s)))

        cu = G.COLOURS["F.Cu"]
        for vx, vy, drill in bd["vias"]:
            ring = px(vx + drill / 2 + 0.15, vy)
            hole = px(vx, vy)
            assert ring == cu, f"via ring at {vx},{vy} is {ring}, copper is {cu}"
            assert hole == G.COLOURS["drill"], f"via hole at {vx},{vy} is {hole}"
        ol = _outline(bd["board"])
        corner = im.getpixel((1, 1))
        assert corner == G.BACKGROUND, f"corner {corner}, background {G.BACKGROUND}"
        assert ol[0] - x0 >= 0
        only = G.render_gerbers(bd["gerbers"], str(work / "edge.png"), layers=["Edge.Cuts"], dpi=dpi)
        cols = {c for _, c in Image.open(only["png"]).convert("RGB").getcolors(1 << 24)}
        assert cu not in cols, "copper drawn though only Edge.Cuts was asked for"
        assert only["layers"] == ["Edge.Cuts"]
        silk = G.render_gerbers(bd["gerbers"], str(work / "silk.png"), layers=["F.Silkscreen"], dpi=dpi)
        assert silk["layers"] == ["F.SilkS"], "KiCad's own layer name picks the layer too"

    P.postcondition(f, lambda rng: (rng.choice(list(BOARD_SEEDS)), rng.choice([200, 400])), holds,
                    seeds=range(3))


def _mutate(case):
    """Change the board after export: a via of a new drill, or a wider outline."""
    bd, kind = case
    b = load(bd["board"])
    if kind == "drill":
        v = pcbnew.PCB_VIA(b)
        x, y, _ = bd["vias"][0]
        v.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(x + 1.3), pcbnew.FromMM(y + 1.3)))
        v.SetDrill(pcbnew.FromMM(0.65))
        v.SetWidth(pcbnew.FromMM(1.1))
        b.Add(v)
    elif kind == "outline":
        for d in b.GetDrawings():
            if d.GetLayer() == pcbnew.Edge_Cuts:
                d.Move(pcbnew.VECTOR2I(pcbnew.FromMM(3), 0))
    else:
        b.SetCopperLayerCount(4)
    save(b, bd["board"])
    forget()
    return case


def test_compare_finds_a_changed_board(work):
    """compare_gerbers_to_board passes the board as exported, and after the board gains a via,
    moves its outline or gets 4 copper layers, it fails naming 'drill', 'outline' or
    'copper_layers'. Catches: a comparison that never fails, Y sign wrong in the outline check,
    drill comparison by count only."""
    def gen(rng):
        return (_board(rng.choice(list(BOARD_SEEDS)), work), rng.choice(["drill", "outline", "layers"]))

    def check(case):
        bd, _ = case
        r = G.compare_gerbers_to_board(bd["gerbers"], bd["board"], drill_dir=bd["drill"])
        assert r["ok"], f"mismatches: {r['mismatches']}"

    P.catches(check, gen, break_it=_mutate,
              named=lambda c: [{"drill": "drill", "outline": "outline", "layers": "copper_layers"}[c[1]]],
              seeds=range(6))


def test_compare_finds_sibling_drill_folder(work):
    """Without drill_dir, the drill folder beside the gerber folder (KiCad's outputs/gerbers +
    outputs/drill layout) is used. Catches: drill files silently not found, so drills never compared."""
    bd = _board(0, work)
    r = G.compare_gerbers_to_board(bd["gerbers"], bd["board"])
    assert r["ok"] and r["board"]["holes"] > 0 and r["gerber"]["holes"] == r["board"]["holes"], r


# ----------------------------------------------------------------------------- hand-written files
def _coord(v_mm, units, intd, decd, zeros):
    """A Gerber coordinate in the given format."""
    v = v_mm / 25.4 if units == "in" else v_mm
    n = int(round(v * 10 ** decd))
    s = str(abs(n)).rjust(intd + decd, "0")
    s = s.lstrip("0") if zeros == "L" else s.rstrip("0")
    s = s or "0"
    return ("-" if n < 0 else "") + s


def _gen_synthetic(rng):
    """Random flashes and draws of circle/rect apertures in mm or inch, leading or trailing zero
    omission, with the expected image extents."""
    units = rng.choice(["mm", "in"])
    zeros = rng.choice(["L", "T"])
    intd, decd = (3, 6) if units == "mm" else (2, 5)
    q = 25.4 / 10 ** decd if units == "in" else 10 ** -decd
    apd = round(rng.uniform(0.2, 2.0) / q) * q
    rw, rh = round(rng.uniform(0.3, 3) / q) * q, round(rng.uniform(0.3, 3) / q) * q
    lines = [f"%FS{zeros}AX{intd}{decd}Y{intd}{decd}*%", "%MOMM*%" if units == "mm" else "%MOIN*%",
             "%LPD*%", "G01*"]
    u = (lambda v: v) if units == "mm" else (lambda v: v / 25.4)
    lines += [f"%ADD10C,{u(apd):.6f}*%", f"%ADD11R,{u(rw):.6f}X{u(rh):.6f}*%"]
    ext = [math.inf, math.inf, -math.inf, -math.inf]

    def grow(x0, y0, x1, y1):
        ext[0], ext[1] = min(ext[0], x0), min(ext[1], y0)
        ext[2], ext[3] = max(ext[2], x1), max(ext[3], y1)

    def c(v):
        return _coord(v, units, intd, decd, zeros)

    def snap(v):
        return round(v / q) * q

    flashes = draws = 0
    for _ in range(rng.randint(1, 8)):
        x, y = snap(rng.uniform(-50, 50)), snap(rng.uniform(-50, 50))
        if rng.random() < 0.5:
            lines += ["D11*", f"X{c(x)}Y{c(y)}D03*"]
            grow(x - rw / 2, y - rh / 2, x + rw / 2, y + rh / 2)
            flashes += 1
        else:
            x2, y2 = snap(rng.uniform(-50, 50)), snap(rng.uniform(-50, 50))
            lines += ["D10*", f"X{c(x)}Y{c(y)}D02*", f"X{c(x2)}Y{c(y2)}D01*"]
            grow(min(x, x2) - apd / 2, min(y, y2) - apd / 2, max(x, x2) + apd / 2, max(y, y2) + apd / 2)
            draws += 1
    lines.append("M02*")
    return {"text": "\n".join(lines) + "\n", "ext": ext, "flashes": flashes, "draws": draws,
            "units": units, "q": q}


def test_synthetic_extents_match(work):
    """Image extents of random flashes/draws in mm or inch, leading or trailing zero omission,
    match the extents worked out from what was written. Catches: inch not scaled to mm, trailing
    zero omission read as leading, rectangle apertures taken as circles."""
    def f(case):
        p = work / "s.gbr"
        p.write_text(case["text"], encoding="ascii")
        e = G.gerber_info(str(p))["files"][0]
        return e

    def holds(case, e):
        tol = 2 * case["q"] + 1e-6
        assert _close(e["ext"], case["ext"], tol), f"ext {e['ext']}, want {case['ext']}"
        assert e["flashes"] == case["flashes"] and e["draws"] == case["draws"]
        assert e["units"] == case["units"]

    P.postcondition(f, _gen_synthetic, holds, seeds=range(60))


HEAD = "%FSLAX46Y46*%\n%MOMM*%\n%ADD10C,0.100000*%\n%ADD11C,1.000000*%\n"


def _render_one(work, text, dpi=254):
    p = work / "one.gbr"
    p.write_text(text, encoding="ascii")
    r = G.render_gerbers(str(p), str(work / "one.png"), dpi=dpi)
    return Image.open(r["png"]).convert("RGB"), r


def _at(im, r, x, y):
    x0, y0, x1, y1 = r["ext"]
    s = r["dpi"] / 25.4
    return im.getpixel((int((x - x0) * s), int((y1 - y) * s)))


def test_clear_polarity_cuts_a_hole(work):
    """A dark 10 mm region with a %LPC% 4 mm region inside renders as a square ring: the centre is
    background, the band is the layer colour. Catches: %LP% ignored, regions (G36/G37) not filled."""
    t = HEAD + ("%LPD*%\nG36*\nX0Y0D02*\nX10000000Y0D01*\nX10000000Y10000000D01*\nX0Y10000000D01*\n"
                "X0Y0D01*\nG37*\n%LPC*%\nG36*\nX3000000Y3000000D02*\nX7000000Y3000000D01*\n"
                "X7000000Y7000000D01*\nX3000000Y7000000D01*\nX3000000Y3000000D01*\nG37*\nM02*\n")
    im, r = _render_one(work, t)
    col = G.COLOURS["other"]
    assert _at(im, r, 5, 5) == G.BACKGROUND, _at(im, r, 5, 5)
    assert _at(im, r, 1.5, 5) == col, _at(im, r, 1.5, 5)
    e = G.gerber_info(str(work / "one.gbr"))["files"][0]
    assert e["regions"] == 2 and _close(e["ext"], [0, 0, 10, 10])


def test_arcs_quadrant_modes(work):
    """A full circle radius 5 drawn with G75 G02 (multi quadrant, one D01) and a quarter arc in
    G74 (single quadrant, unsigned I/J) both reach their true extents. Catches: G74 offsets taken
    as signed, a full circle (start == end) drawn as nothing, arc direction reversed (a G03
    quarter from (5,0) to (0,5) about the origin bulges to +x,+y; G02 would sweep 270 degrees)."""
    full = HEAD + "D10*\nG75*\nX5000000Y0D02*\nG02*\nX5000000Y0I-5000000J0D01*\nM02*\n"
    p = work / "c.gbr"
    p.write_text(full, encoding="ascii")
    e = G.gerber_info(str(p))["files"][0]
    assert _close(e["path_ext"], [-5, -5, 5, 5], 0.01), e["path_ext"]
    assert _close(e["ext"], [-5.05, -5.05, 5.05, 5.05], 0.01), e["ext"]       # of what is drawn, 0.1 mm wide
    q74 = HEAD + "D10*\nG74*\nX5000000Y0D02*\nG03*\nX0Y5000000I5000000J0D01*\nM02*\n"
    p.write_text(q74, encoding="ascii")
    e = G.gerber_info(str(p))["files"][0]
    assert _close(e["path_ext"], [0, 0, 5, 5], 0.01), e["path_ext"]
    big = HEAD + "D10*\nG75*\nX5000000Y0D02*\nG02*\nX0Y5000000I-5000000J0D01*\nM02*\n"
    p.write_text(big, encoding="ascii")
    e = G.gerber_info(str(p))["files"][0]
    assert _close(e["path_ext"], [-5, -5, 5, 5], 0.01), e["path_ext"]


def test_macro_and_step_repeat(work):
    """An aperture macro (a circle primitive with an expression diameter and an outline primitive)
    flashed 2 x 3 times by %SR%: 6 flashes, extents from the macro's true size. Catches: macro
    variables or expressions ($1+$1, x for multiply) not evaluated, step-and-repeat ignored."""
    t = ("%FSLAX46Y46*%\n%MOMM*%\n%AMTEST*\n1,1,$1+$1,0,0*\n4,1,3,-1,-1,1,-1,1,3,-1,-1,0*%\n"
         "%ADD12TEST,0.5*%\n%SRX2Y3I10J20*%\nD12*\nX0Y0D03*\n%SR*%\nM02*\n")
    p = work / "m.gbr"
    p.write_text(t, encoding="ascii")
    e = G.gerber_info(str(p))["files"][0]
    assert e["flashes"] == 6, e
    assert _close(e["ext"], [-1, -1, 11, 43], 1e-3), e["ext"]


def test_a_moire_is_rings_and_a_cross(work):
    """Primitive 6 (Gerber spec, section 4.5.1.8, now deprecated): from the outer diameter inwards, rings th wide with gap between them, at most n, and
    two bars crossed. Read back as dark or clear at points along a line between the bars, where only the rings are.
    Catches: a ring's hole larger than the ring, the gap forgotten, one ring too many."""
    def gen(rng):
        return {"od": rng.choice([6.0, 8.0]), "th": rng.choice([0.3, 0.5]), "gap": rng.choice([0.3, 0.7]), "n": rng.randint(1, 4)}

    def check(c):
        shapes = G._macro([f"6,0,0,{c['od']},{c['th']},{c['gap']},{c['n']},0.1,10,0"], [], 1.0)

        def dark(x, y):
            on = False
            for poly, d in shapes:      # the last shape that covers a point decides
                inside = False
                for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
                    if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
                        inside = not inside
                on = d if inside else on
            return on
        rings = [(c["od"] / 2 - k * (c["th"] + c["gap"]), c["od"] / 2 - k * (c["th"] + c["gap"]) - c["th"]) for k in range(c["n"])]
        for k in range(1, 400):
            r = k * 0.011
            if min(abs(r - e) for ring in rings for e in ring) < 0.04 or r < 0.2:      # circles are drawn with corners
                continue
            assert dark(r * math.cos(0.7), r * math.sin(0.7)) is any(b < r < a for a, b in rings), (c, r)
        assert dark(4.7, 0) and dark(0, -4.7) and not dark(4.7, 0.3) and not dark(5.3, 0)
    P.for_all(gen, check, seeds=range(12))


def test_excellon_dialects(work):
    """Inch, integer coordinates with leading zeros kept (trailing omitted), G85 slots and route-mode slots: hole
    count, slot count and diameters in mm. Catches: INCH not scaled, LZ integer coordinates read as
    right-aligned, a slot counted as two holes, route mode (M15/M16) points counted as holes."""
    t = ("M48\nINCH,LZ\nT1C0.0400\nT2C0.1260\n%\nG90\nG05\nT1\nX01Y01\nX02Y01\nT2\nX015Y02G85X025Y02\n"
         "G00X03Y03\nM15\nG01X04Y03\nM16\nG05\nM30\n")
    p = work / "x-NPTH.drl"
    p.write_text(t, encoding="ascii")
    e = G.gerber_info(str(p))["files"][0]
    assert e["kind"] == "drill" and e["holes"] == 4 and e["slots"] == 2, e
    assert set(e["by_d"]) == {f"{0.04 * 25.4:.{G.DIAM_DECIMALS}f}", f"{0.126 * 25.4:.{G.DIAM_DECIMALS}f}"}, e
    assert e["npth"] == 4 and e["pth"] == 0, "file name says NPTH"


# ----------------------------------------------------------------------------- hostile input
def _gen_hostile(rng):
    k = rng.randrange(9)
    return k


def test_hostile_input_refused(work):
    """Missing paths, empty folders, non-gerber files, zero/negative/NaN dpi, an output that is not
    .png, a layer filter matching nothing: ValueError/FileNotFoundError/TypeError only. Catches: a
    crash (IndexError on an empty folder, ZeroDivisionError on dpi 0) or a silent empty answer."""
    empty = work / "empty"
    empty.mkdir(exist_ok=True)
    junk = work / "junk.gbr"
    junk.write_text("hello world\n", encoding="ascii")
    good = work / "good.gbr"
    good.write_text(HEAD + "D11*\nX0Y0D03*\nM02*\n", encoding="ascii")
    calls = [
        lambda: G.gerber_info(str(work / "nope")),
        lambda: G.gerber_info(str(empty)),
        lambda: G.gerber_info(str(junk)),
        lambda: G.render_gerbers(str(good), str(work / "o.png"), dpi=0),
        lambda: G.render_gerbers(str(good), str(work / "o.png"), dpi=float("nan")),
        lambda: G.render_gerbers(str(good), str(work / "o.jpg")),
        lambda: G.render_gerbers(str(good), str(work / "o.png"), layers=["F.Cu"]),
        lambda: G.compare_gerbers_to_board(str(empty), str(work / "none.kicad_pcb")),
        lambda: G.gerber_info(12),
    ]

    def f(k):
        try:
            calls[k]()
        except ALLOWED:
            return "refused"
        return "accepted"

    P.postcondition(f, _gen_hostile, lambda k, out: out == "refused", seeds=range(40))


def test_the_layer_is_known_by_other_programs_names():
    """Files of 90 makers: what Eagle, Altium and DipTrace call their layers was "other", so a picture of the set had no copper or outline.
    A name that only contains such a word stays unknown."""
    told = {"neo.topsilkscreen.ger": "F.SilkS", "silkscreen_bottom.gbr": "B.SilkS", "solderpaste_top.gbr": "F.Paste", "Bot_Silk.gbr": "B.SilkS",
            "aaduino-v2.toplayer.ger": "F.Cu", "x-CopperBottom.gbr": "B.Cu", "ifusb_l.boardoutline.ger": "Edge.Cuts", "b.soldermask_top.gbr": "F.Mask",
            "laptop_paste.gbr": "other", "desktop.gbr": "other", "myoutlines.gbr": "other", "x-F_Cu.gbr": "F.Cu", "top_silk-B_Mask.gbr": "B.Mask"}
    assert {n: G.guess_layer(n, None) for n in told} == told
    assert G.guess_layer("neo.topsilkscreen.ger", "Copper,L1,Top,Signal") == "F.Cu"

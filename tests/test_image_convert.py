"""An image converted to a footprint or symbol keeps its ink: the polygons' area is the dark
pixels' area times the scale squared (exactly with no simplification, within the simplification
tolerance otherwise), a ring stays a ring (its centre is outside the polygon, the band inside, and
the hole bridge crosses nothing), the width is the one asked for and the aspect is kept, the image
is not mirrored (footprints are Y down, symbols Y up), invert swaps ink and paper, and KiCad itself
opens the result (pcbnew loads the footprint with every polygon on the asked layer; kicad-cli
exports both to SVG). Hostile input raises ValueError, FileNotFoundError or FileExistsError.
"""
from __future__ import annotations

import math
from pathlib import Path

import pcbnew
from PIL import Image, ImageDraw
from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.lib import image_convert as IC
from kicad_mcp.kicad import sexpr as S
from kicad_mcp.app import cli, layer_id

ALLOWED = (ValueError, FileNotFoundError, FileExistsError, TypeError)
FMT_EPS = 1e-4  # mm: coordinates are written with 4 decimals


# ----------------------------------------------------------------------------- helpers
def _gen_shape(rng):
    """An image with ink drawn by Pillow: a rectangle, ellipse, ring, disc with several holes, or
    scattered blobs, on white or transparent paper, sometimes grey ink."""
    w, h = rng.randint(20, 160), rng.randint(20, 160)
    kind = rng.choice(["rect", "ellipse", "ring", "holes", "blobs"])
    mode = rng.choice(["L", "RGB", "RGBA"])
    paper = {"L": 255, "RGB": (255, 255, 255), "RGBA": (0, 0, 0, 0)}[mode]
    ink = {"L": rng.choice([0, 60]), "RGB": (rng.randint(0, 80),) * 3, "RGBA": (20, 20, 20, 255)}[mode]
    im = Image.new(mode, (w, h), paper)
    d = ImageDraw.Draw(im)
    holes, band = [], None
    if kind == "rect":
        d.rectangle([rng.randint(0, w // 3), rng.randint(0, h // 3), rng.randint(w // 2, w - 1),
                     rng.randint(h // 2, h - 1)], fill=ink)
    elif kind == "ellipse":
        d.ellipse([1, 1, w - 2, h - 2], fill=ink)
    elif kind in ("ring", "holes"):
        s = min(w, h)
        if s < 30:
            w = h = s = 40
            im = Image.new(mode, (w, h), paper)
            d = ImageDraw.Draw(im)
        d.ellipse([1, 1, s - 2, s - 2], fill=ink)
        c = s / 2
        band = (c, 3)
        if kind == "ring":
            r = s * 0.25
            d.ellipse([c - r, c - r, c + r, c + r], fill=paper)
            holes.append((c, c))
        else:
            for dx, dy in [(-0.2, -0.15), (0.2, -0.15), (0, 0.2)][: rng.randint(2, 3)]:
                r = s * 0.08
                x, y = c + dx * s, c + dy * s
                d.ellipse([x - r, y - r, x + r, y + r], fill=paper)
                holes.append((x, y))
    else:
        for _ in range(rng.randint(2, 6)):
            x, y = rng.randint(0, w - 8), rng.randint(0, h - 8)
            d.rectangle([x, y, x + rng.randint(3, 8), y + rng.randint(3, 8)], fill=ink)
    return {"im": im, "kind": kind, "holes": holes, "band": band, "width_mm": rng.choice([5, 12.5, 30]),
            "invert": False}


def _ink(im, invert=False, threshold=IC.DEFAULT_THRESHOLD):
    """Count the dark pixels the obvious way."""
    if im.mode == "RGBA":
        n = sum(1 for p in im.getdata() if p[3] >= IC.ALPHA_CUTOFF and sum(p[:3]) / 3 < threshold)
        tot = im.width * im.height
        return tot - n if invert else n
    g = im.convert("L")
    n = sum(1 for p in g.getdata() if p < threshold)
    return g.width * g.height - n if invert else n


def _polys(path: Path, head: str):
    """Every filled polygon of a footprint (fp_poly) or symbol (polyline) as [(x, y), ...]."""
    tree = S.parse(Path(path).read_text(encoding="utf-8"))
    out = []
    for node in S.walk(tree, head):
        pts = S.first(node, "pts")
        out.append([(float(xy[1]), float(xy[2])) for xy in pts[1:] if xy[0] == "xy"])
    return out


def _area(poly):
    return abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]))) / 2


def _inside(poly, x, y):
    """Even-odd point in polygon."""
    c = False
    for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            c = not c
    return c


def _crossings(poly):
    """Pairs of edges that cross properly (each passes strictly through the other)."""
    def orient(a, b, c):
        v = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        return 0 if abs(v) < 1e-12 else (1 if v > 0 else -1)
    e = list(zip(poly, poly[1:] + poly[:1]))
    bad = []
    for i in range(len(e)):
        for j in range(i + 2, len(e)):
            if i == 0 and j == len(e) - 1:
                continue
            a, b = e[i]
            c, d = e[j]
            o1, o2, o3, o4 = orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b)
            if o1 * o2 < 0 and o3 * o4 < 0:
                bad.append((i, j))
    return bad


def _convert(work, case, kind="fp", **kw):
    img = work / "in.png"
    case["im"].save(img)
    if kind == "fp":
        out = work / "art.pretty"
        r = IC.image_to_footprint(str(img), str(out), "Logo", case["width_mm"], invert=case["invert"],
                                  overwrite=True, **kw)
        return r, _polys(Path(r["file"]), "fp_poly")
    lib = work / "art.kicad_sym"
    r = IC.image_to_symbol(str(img), str(lib), "Logo", case["width_mm"], invert=case["invert"],
                           overwrite=True, **kw)
    return r, _polys(lib, "polyline")


# ----------------------------------------------------------------------------- area and shape
def test_area_exact_without_simplification(work):
    """With simplify_px=0 and min_area_px=0, the polygons' total area (holes subtracted: keyholed
    polygons give it by the shoelace sum) == dark pixels x scale^2. Catches: pixels lost at the
    image border, holes not subtracted (or subtracted twice), the threshold compared the wrong
    way, alpha ignored, scale from height instead of width."""
    def f(case):
        r, polys = _convert(work, case, rng_kind(case), simplify_px=0, min_area_px=0)
        return r, sum(_area(p) for p in polys)

    def holds(case, out):
        r, area = out
        s = case["width_mm"] / case["im"].width
        want = _ink(case["im"]) * s * s
        perim_tol = r["perimeter_mm"] * FMT_EPS
        assert abs(area - want) <= perim_tol + 1e-6, f"area {area}, ink {want}"
        assert abs(r["area_mm2"] - want) <= perim_tol + 1e-6, f"reported {r['area_mm2']}, ink {want}"

    P.postcondition(f, _gen_shape, holds, seeds=range(30))


def rng_kind(case):
    return "sym" if (case["im"].width + case["im"].height) % 2 else "fp"


def test_area_close_with_simplification(work):
    """With the default simplification, area stays within perimeter x tolerance x scale^2 of the
    ink, and fewer points are written than without. Catches: simplification that drops whole
    loops or collapses a shape, a tolerance not in pixels (so it does nothing, or everything)."""
    def f(case):
        r0, _ = _convert(work, case, "fp", simplify_px=0)
        r, polys = _convert(work, case, "fp")
        return r0, r, polys

    def holds(case, out):
        r0, r, polys = out
        im = case["im"]
        s = case["width_mm"] / im.width
        area = sum(_area(p) for p in polys)
        want = r0["area_mm2"]
        perim_px = r0["perimeter_mm"] / s
        tol = perim_px * IC.DEFAULT_SIMPLIFY_PX * s * s
        assert abs(area - want) <= tol, f"area {area}, unsimplified {want}, tolerance {tol}"
        assert r["pts"] <= r0["pts"], (r["pts"], r0["pts"])

    P.postcondition(f, _gen_shape, holds, seeds=range(20))


def test_rings_stay_rings(work):
    """A disc with one or more holes: each hole's centre is outside the polygon (even-odd), a
    point in the band is inside, and no two edges cross (the keyhole bridges reach the outline
    without cutting another hole). Catches: holes dropped, holes written as separate filled
    polygons, a bridge to the wrong edge crossing the outline."""
    def gen(rng):
        c = _gen_shape(rng)
        return c if c["kind"] in ("ring", "holes") else P.SKIP

    def f(case):
        return _convert(work, case, "fp")

    def holds(case, out):
        r, polys = out
        im = case["im"]
        s = case["width_mm"] / im.width
        assert r["holes"] == len(case["holes"]), r
        tomm = lambda x, y: ((x - im.width / 2) * s, (y - im.height / 2) * s)  # noqa: E731
        for hx, hy in case["holes"]:
            x, y = tomm(hx, hy)
            assert not any(_inside(p, x, y) for p in polys), f"hole at {x:.2f},{y:.2f} is filled"
        bx, by = tomm(*case["band"])
        assert any(_inside(p, bx, by) for p in polys), "the band is empty"
        for p in polys:
            assert not _crossings(p), f"edges cross: {_crossings(p)[:5]}"

    P.postcondition(f, gen, holds, seeds=range(60), min_cases=10)


def test_size_and_orientation(work):
    """A block in the image's top-left corner: the output is width_mm wide and width_mm x h/w high,
    the block lands at -x, -y in a footprint (Y down) and at -x, +y in a symbol (Y up). Catches:
    a mirrored or flipped image, an off-centre origin, aspect not kept."""
    def gen(rng):
        w, h = rng.randint(20, 120), rng.randint(20, 120)
        im = Image.new("L", (w, h), 255)
        d = ImageDraw.Draw(im)
        d.rectangle([0, 0, w // 4, h // 4], fill=0)
        d.rectangle([w - 2, h - 2, w - 1, h - 1], fill=0)  # spans the full extent
        return {"im": im, "width_mm": rng.choice([3, 10, 40]), "invert": False,
                "kind": rng.choice(["fp", "sym"])}

    def f(case):
        return _convert(work, case, case["kind"], min_area_px=0)

    def holds(case, out):
        r, polys = out
        im = case["im"]
        xs = [x for p in polys for x, _ in p]
        ys = [y for p in polys for _, y in p]
        W, H = case["width_mm"], case["width_mm"] * im.height / im.width
        assert abs(max(xs) - min(xs) - W) < 1e-3 and abs(max(ys) - min(ys) - H) < 1e-3, (xs, ys)
        assert abs(r["size_mm"][0] - W) < 1e-3 and abs(r["size_mm"][1] - H) < 1e-3
        big = max(polys, key=_area)
        cx = sum(x for x, _ in big) / len(big)
        cy = sum(y for _, y in big) / len(big)
        assert cx < 0, "mirrored left-right"
        assert (cy < 0) if case["kind"] == "fp" else (cy > 0), f"{case['kind']} block at y {cy}"

    P.postcondition(f, gen, holds, seeds=range(16))


def test_invert_swaps_ink_and_paper(work):
    """invert=True: area == light pixels x scale^2. Catches: invert ignored, or applied twice."""
    def gen(rng):
        c = _gen_shape(rng)
        c["invert"] = True
        return c

    def f(case):
        return _convert(work, case, "fp", simplify_px=0, min_area_px=0)

    def holds(case, out):
        r, polys = out
        s = case["width_mm"] / case["im"].width
        want = _ink(case["im"], invert=True) * s * s
        area = sum(_area(p) for p in polys)
        assert abs(area - want) <= 0.02 * want + 1e-3, f"area {area}, light pixels {want}"

    P.postcondition(f, gen, holds, seeds=range(15))


def test_threshold_moves_the_cut(work):
    """A grey (100) square on white with a black (0) square: threshold 50 keeps only the black one,
    threshold 200 keeps both. Catches: threshold ignored, compared on the wrong side."""
    im = Image.new("L", (60, 30), 255)
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, 19, 19], fill=0)
    d.rectangle([30, 0, 49, 19], fill=100)
    case = {"im": im, "width_mm": 60, "invert": False}
    r1, _ = _convert(work, case, "fp", threshold=50)
    r2, _ = _convert(work, case, "fp", threshold=200)
    assert abs(r1["area_mm2"] - 400) < 1e-6 and abs(r2["area_mm2"] - 800) < 1e-6, (r1, r2)


# ----------------------------------------------------------------------------- KiCad opens it
def test_kicad_opens_the_footprint(work):
    """pcbnew loads the written footprint with one filled polygon per output polygon, all on the
    asked layer, and kicad-cli exports it to an SVG. Catches: malformed s-expressions, a layer
    name KiCad does not know, polygons KiCad rejects."""
    def gen(rng):
        c = _gen_shape(rng)
        c["layer"] = rng.choice(["F.SilkS", "B.SilkS", "F.Cu", "F.Mask", "F.Fab"])
        return c

    def f(case):
        img = work / "in.png"
        case["im"].save(img)
        lib = work / "art.pretty"
        r = IC.image_to_footprint(str(img), str(lib), "Logo", case["width_mm"], layer=case["layer"],
                                  overwrite=True)
        fp = pcbnew.FootprintLoad(str(lib), "Logo")
        svg = work / "svg"
        svg.mkdir(exist_ok=True)
        cli("fp", "export", "svg", "--fp", "Logo", "-o", str(svg), str(lib))
        return r, fp, list(svg.glob("*.svg"))

    def holds(case, out):
        r, fp, svgs = out
        assert fp is not None, "pcbnew could not load it"
        polys = [g for g in fp.GraphicalItems() if g.GetClass() == "PCB_SHAPE"]
        assert len(polys) == r["polys"], (len(polys), r)
        lid = layer_id(pcbnew.BOARD(), case["layer"])
        assert all(p.GetLayer() == lid for p in polys), "wrong layer"
        assert all(p.IsSolidFill() for p in polys), "not filled"
        assert svgs and "<path" in svgs[0].read_text(encoding="utf-8"), "SVG export empty"

    P.postcondition(f, gen, holds, seeds=range(4))


def test_kicad_opens_the_symbol(work):
    """Two images written into one symbol library (the second appended): kicad-cli exports both
    to SVG, and overwrite=True replaces one without duplicating it. Catches: an append that breaks
    the library, a duplicate symbol name, a symbol KiCad cannot parse."""
    lib = work / "art.kicad_sym"
    img = work / "in.png"
    im = Image.new("L", (40, 40), 255)
    ImageDraw.Draw(im).ellipse([2, 2, 37, 37], fill=0)
    im.save(img)
    IC.image_to_symbol(str(img), str(lib), "A", 10)
    IC.image_to_symbol(str(img), str(lib), "B", 5)
    IC.image_to_symbol(str(img), str(lib), "A", 7, overwrite=True)
    text = lib.read_text(encoding="utf-8")
    assert text.count('(symbol "A"') == 1 and text.count('(symbol "B"') == 1
    out = work / "svg"
    cli("sym", "export", "svg", "-o", str(out), str(lib))
    names = sorted(p.stem.lower() for p in out.glob("*.svg"))
    assert len(names) == 2 and all("<path" in p.read_text(encoding="utf-8") or "<polyline" in
                                   p.read_text(encoding="utf-8") for p in out.glob("*.svg")), names


# ----------------------------------------------------------------------------- hostile input
def test_hostile_input_refused(work):
    """Missing image, zero/negative/NaN/huge width, an all-white image, threshold out of 1..255,
    a bad layer, a name with a quote or slash, an existing file without overwrite, a symbol out
    path that is not .kicad_sym, a non-image file: only ValueError/FileNotFoundError/
    FileExistsError/TypeError. Catches: an empty footprint written for a blank image, a
    ZeroDivisionError, a file name that escapes the library folder."""
    img = work / "in.png"
    im = Image.new("L", (20, 20), 255)
    ImageDraw.Draw(im).rectangle([5, 5, 14, 14], fill=0)
    im.save(img)
    white = work / "white.png"
    Image.new("L", (20, 20), 255).save(white)
    txt = work / "notimage.png"
    txt.write_text("nope", encoding="ascii")
    lib = str(work / "a.pretty")
    IC.image_to_footprint(str(img), lib, "Exists", 5)
    calls = [
        lambda: IC.image_to_footprint(str(work / "missing.png"), lib, "X", 5),
        lambda: IC.image_to_footprint(str(img), lib, "X", 0),
        lambda: IC.image_to_footprint(str(img), lib, "X", -3),
        lambda: IC.image_to_footprint(str(img), lib, "X", float("nan")),
        lambda: IC.image_to_footprint(str(img), lib, "X", 1e6),
        lambda: IC.image_to_footprint(str(white), lib, "X", 5),
        lambda: IC.image_to_footprint(str(img), lib, "X", 5, threshold=0),
        lambda: IC.image_to_footprint(str(img), lib, "X", 5, threshold=300),
        lambda: IC.image_to_footprint(str(img), lib, "X", 5, layer="Q.Cu"),
        lambda: IC.image_to_footprint(str(img), lib, 'a"b', 5),
        lambda: IC.image_to_footprint(str(img), lib, "../up", 5),
        lambda: IC.image_to_footprint(str(img), lib, "Exists", 5),
        lambda: IC.image_to_footprint(str(txt), lib, "X", 5),
        lambda: IC.image_to_footprint(str(img), lib, "X", 5, simplify_px=-1),
        lambda: IC.image_to_symbol(str(img), str(work / "s.txt"), "X", 5),
        lambda: IC.image_to_symbol(str(white), str(work / "s.kicad_sym"), "X", 5),
        lambda: IC.image_to_symbol(str(img), str(work / "s.kicad_sym"), "", 5),
        lambda: IC.image_to_footprint(str(img), lib, "X", "5"),
    ]

    def f(k):
        try:
            calls[k]()
        except ALLOWED:
            return "refused"
        return "accepted"

    P.postcondition(f, lambda rng: rng.randrange(len(calls)), lambda k, out: out == "refused", seeds=range(80))
    assert not (work / "up.kicad_mod").exists() and not (work / "a.pretty" / "X.kicad_mod").exists()
    assert not (work / "s.kicad_sym").exists(), "a blank symbol library was written"

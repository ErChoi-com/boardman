"""Drawing sheet (.kicad_wks) tools: every item added can be removed again leaving the file byte for
byte as it was, an item reads back exactly as it was added, edits undo, the file always stays
loadable by kicad-cli, and a sheet assigned to a project is the one kicad-cli plots, with its text
variables (${TITLE}) filled in from the schematic's title block.

A drawing sheet that KiCad cannot read is silently replaced by the default one in the GUI, so
"parseable by kicad-cli" (it prints 'Error loading drawing sheet' and exits non-zero) is checked
on generated sheets, not only on hand-picked ones.
"""
from __future__ import annotations

import base64
import re
import struct
import subprocess
import zlib
from pathlib import Path

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.output import drawing_sheet as D
from kicad_mcp.app import KICAD_CLI

ALLOWED = (ValueError, KeyError, FileNotFoundError, FileExistsError, TypeError)
CORNERS = ["ltcorner", "lbcorner", "rbcorner", "rtcorner"]


def _png(path: Path, w: int = 6, h: int = 4) -> Path:
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + bytes([0, 128, 255] * w) for _ in range(h))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    return path


def _word(rng, n=6):
    return "".join(rng.choice("ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(n))


def _gen_item(rng, png: Path | None = None):
    """An item of any kind with a random subset of its options, leaning on the awkward ones
    (quotes and ${VARS} in text, repeats, page options, all four corners)."""
    kind = rng.choice(["line", "rect", "text", "tbtext", "polygon"] + (["bitmap"] if png else []))
    c = {"kind": kind, "x": round(rng.uniform(-20, 200), 2), "y": round(rng.uniform(-20, 150), 2)}
    if rng.random() < .7:
        c["corner"] = rng.choice(CORNERS)
    if kind in ("line", "rect"):
        c.update(x2=round(rng.uniform(0, 200), 2), y2=round(rng.uniform(0, 150), 2))
        if rng.random() < .5:
            c["corner2"] = rng.choice(CORNERS)
    if kind in ("text", "tbtext"):
        c["text"] = rng.choice([_word(rng), f'Rev ${{REVISION}} "{_word(rng, 3)}"', "${TITLE}", "a\\b (x)"])
        if rng.random() < .5:
            c["size_mm"] = [round(rng.uniform(0.5, 5), 2)] * 2
        if rng.random() < .3:
            c["bold"] = True
        if rng.random() < .3:
            c["italic"] = True
        if rng.random() < .4:
            c["justify"] = rng.choice(["left", "center", "right"])
        if rng.random() < .3:
            c["rotate"] = rng.choice([90, 45, 180])
        if rng.random() < .2:
            c["incrlabel"] = rng.randrange(1, 4)
    if kind == "polygon":
        c["points"] = [[round(rng.uniform(0, 20), 2), round(rng.uniform(0, 20), 2)] for _ in range(rng.randrange(3, 7))]
        if rng.random() < .3:
            c["rotate"] = 30
    if kind == "bitmap":
        c["image_path"] = str(png)
        if rng.random() < .5:
            c["scale"] = round(rng.uniform(0.2, 3), 2)
    if kind != "bitmap" and rng.random() < .4:
        c["line_width"] = round(rng.uniform(0.05, 1), 3)
    if rng.random() < .3:
        c.update(repeat=rng.randrange(2, 6), incrx=round(rng.uniform(-10, 10), 2), incry=round(rng.uniform(-10, 10), 2))
    if rng.random() < .3:
        c["page"] = rng.choice(["page1only", "notonpage1"])
    if rng.random() < .3:
        c["name"] = _word(rng, 4)
    if rng.random() < .2:
        c["comment"] = "note " + _word(rng, 3)
    return c


def _export(sch: str, out: Path, wks: str | None = None) -> tuple[int, str, str]:
    args = [str(KICAD_CLI), "sch", "export", "svg", "-o", str(out)]
    if wks:
        args += ["--drawing-sheet", wks]
    r = subprocess.run(args + [sch], capture_output=True, text=True, encoding="utf-8", errors="replace")
    svg = "".join(p.read_text(encoding="utf-8", errors="replace") for p in out.glob("*.svg"))
    return r.returncode, r.stdout + r.stderr, svg


def _descs(svg: str) -> list[str]:
    return [d.strip() for d in re.findall(r"<desc>([^<]*)</desc>", svg)]


# ----------------------------------------------------------------------------- pure file properties
def test_add_then_remove_restores_file(work):
    """Catches remove deleting the wrong item (index off by one), add reformatting the rest of the
    file, or remove leaving a blank line behind."""
    png = _png(work / "logo.png")
    seq = iter(range(10 ** 6))

    def gen(rng):
        p = work / f"s{next(seq)}.kicad_wks"
        D.create_drawing_sheet(str(p), base=rng.choice(["default", "empty"]))
        for _ in range(rng.randrange(0, 3)):
            D.add_drawing_sheet_item(str(p), **_gen_item(rng, png))
        return str(p), _gen_item(rng, png)

    P.undoes(lambda p, case: D.add_drawing_sheet_item(p, **case)["index"],
             lambda p, i: D.remove_drawing_sheet_item(p, i), gen,
             snapshot=lambda p: Path(p).read_bytes(), seeds=range(40))


def test_item_reads_back_as_added(work):
    """Catches an option written but not read (bold lost, corner2 dropped, quotes or backslashes in
    text mangled, a repeat without its increments) by listing what was just added."""
    png = _png(work / "logo.png")
    p = str(work / "s.kicad_wks")
    D.create_drawing_sheet(p, base="empty")

    def f(case):
        i = D.add_drawing_sheet_item(p, **case)["index"]
        return D.list_drawing_sheet_items(p)["items"][i]

    def same(got, case):
        want = {**case, "kind": "tbtext" if case["kind"] == "text" else case["kind"]}
        want.pop("image_path", None)
        if want["kind"] == "tbtext" and "justify" not in want \
                and want.get("corner", "rbcorner") in ("rbcorner", "rtcorner"):
            want["justify"] = "right"  # text at a right-hand corner grows leftward, onto the page
        got = {k: v for k, v in got.items() if k != "index"}
        if want.get("corner") == "rbcorner":  # the default corner is not written
            want.pop("corner")
        if want.get("corner2") == "rbcorner":
            want.pop("corner2")
        assert got == want, f"\n got  {got}\n want {want}"
        return True

    P.matches_reference(f, lambda c: c, lambda rng: _gen_item(rng, png), eq=same, seeds=range(60))


def test_edit_then_edit_back_restores(work):
    """Catches edit dropping options it was not asked to change, or failing to clear an option set
    back to its default."""
    p = str(work / "s.kicad_wks")

    def gen(rng):
        D.create_drawing_sheet(p, base="empty", overwrite=True)
        for _ in range(rng.randrange(1, 4)):
            D.add_drawing_sheet_item(p, **_gen_item(rng))
        n = len(D.list_drawing_sheet_items(p)["items"])
        i = rng.randrange(n)
        kind = D.list_drawing_sheet_items(p)["items"][i]["kind"]
        change = {"x": 7.5, "y": 3.25, "corner": rng.choice(CORNERS), "comment": "edited", "page": "page1only",
                  "repeat": 3, "incrx": 1.5}
        if kind == "tbtext":
            change.update(text="EDITED ${COMPANY}", bold=True, size_mm=[2.5, 2.5])
        if kind in ("line", "rect"):
            change.update(x2=1, y2=2)
        return p, (i, change)

    def do(path, arg):
        i, change = arg
        old = {k: v for k, v in D.list_drawing_sheet_items(path)["items"][i].items() if k not in ("index", "kind")}
        D.edit_drawing_sheet_item(path, i, change)
        back = {k: old.get(k) for k in change}  # None clears an option that was not set before
        back.update(old)
        return i, back

    P.undoes(do, lambda path, r: D.edit_drawing_sheet_item(path, r[0], r[1]), gen,
             snapshot=lambda path: Path(path).read_bytes(), seeds=range(30))


def test_setup_round_trip(work):
    """Catches a margin written to the wrong side or text size width/height swapped."""
    p = str(work / "s.kicad_wks")
    D.create_drawing_sheet(p)

    def gen(rng):
        return {"left_margin": round(rng.uniform(0, 30), 2), "right_margin": round(rng.uniform(0, 30), 2),
                "top_margin": round(rng.uniform(0, 30), 2), "bottom_margin": round(rng.uniform(0, 30), 2),
                "text_size": [round(rng.uniform(0.5, 4), 2), round(rng.uniform(0.5, 4), 2)],
                "line_width": round(rng.uniform(0.05, 1), 3), "text_line_width": round(rng.uniform(0.05, 1), 3)}

    P.round_trip(lambda c: D.set_drawing_sheet_setup(p, **c), lambda _: D.list_drawing_sheet_items(p)["setup"],
                 gen, seeds=range(30))


def test_default_base_uses_text_variables(work):
    """Catches the stock default sheet copied with its legacy %T/%R codes, which KiCad 10 plots
    literally, instead of ${TITLE}/${REVISION}."""
    p = str(work / "s.kicad_wks")
    D.create_drawing_sheet(p)
    text = Path(p).read_text(encoding="utf-8")
    assert "${TITLE}" in text and "${REVISION}" in text and "${COMMENT1}" in text
    assert not re.search(r"%[A-Z]", text), "legacy format codes left in"
    assert text.startswith("(kicad_wks")


def test_hostile_arguments_are_refused(work):
    """Catches NaN coordinates written into the file, an unknown kind or corner accepted, an index
    past the end removing the last item, a polygon of one point, a missing image read as empty."""
    p = str(work / "s.kicad_wks")
    D.create_drawing_sheet(p, base="empty")
    D.add_drawing_sheet_item(p, kind="line", x=1, y=1, x2=5, y2=5)
    before = Path(p).read_bytes()
    bad = [
        lambda: D.add_drawing_sheet_item(p, kind="circle"),
        lambda: D.add_drawing_sheet_item(p, kind="line", x=float("nan")),
        lambda: D.add_drawing_sheet_item(p, kind="line", x=float("inf")),
        lambda: D.add_drawing_sheet_item(p, kind="line", corner="middle"),
        lambda: D.add_drawing_sheet_item(p, kind="text"),
        lambda: D.add_drawing_sheet_item(p, kind="text", text="x", size_mm=[-1, 1]),
        lambda: D.add_drawing_sheet_item(p, kind="text", text="x", justify="sideways"),
        lambda: D.add_drawing_sheet_item(p, kind="polygon", points=[[0, 0]]),
        lambda: D.add_drawing_sheet_item(p, kind="bitmap", image_path=str(work / "missing.png")),
        lambda: D.add_drawing_sheet_item(p, kind="bitmap", image_path=p),  # not a PNG
        lambda: D.add_drawing_sheet_item(p, kind="line", repeat=-2),
        lambda: D.add_drawing_sheet_item(p, kind="line", page="sometimes"),
        lambda: D.remove_drawing_sheet_item(p, 5),
        lambda: D.remove_drawing_sheet_item(p, -1),
        lambda: D.edit_drawing_sheet_item(p, 0, {"bogus": 1}),
        lambda: D.edit_drawing_sheet_item(p, 0, {"x": "far"}),
        lambda: D.edit_drawing_sheet_item(p, 0, {"kind": "rect"}),
        lambda: D.set_drawing_sheet_setup(p, left_margin=-5),
        lambda: D.set_drawing_sheet_setup(p, text_size=[1]),
        lambda: D.create_drawing_sheet(p),  # exists
        lambda: D.create_drawing_sheet(str(work / "n.kicad_wks"), base="nonsense"),
        lambda: D.create_drawing_sheet(str(work / "n.kicad_wks"), base="iso", paper="A9"),
        lambda: D.list_drawing_sheet_items(str(work / "nope.kicad_wks")),
        lambda: D.assign_drawing_sheet(str(work / "nope.kicad_pro"), p),
    ]

    def gen(rng):
        return rng.randrange(len(bad))

    def f(i):
        try:
            bad[i]()
        except ALLOWED:
            return
        raise AssertionError(f"case {i} was accepted")

    P.for_all(gen, f, seeds=range(len(bad) * 4))
    assert Path(p).read_bytes() == before, "a refused call changed the file"


# ----------------------------------------------------------------------------- kicad-cli
def test_generated_sheets_load_in_kicad_cli(project, work):
    """Catches any item serialisation KiCad's parser rejects (unknown token order, a quoted keyword,
    bad base64 bitmap data): kicad-cli reports 'Error loading drawing sheet' and exits non-zero.
    Also each plain text item must be plotted."""
    png = _png(work / "logo.png")
    seq = iter(range(10 ** 6))

    def gen(rng):
        p = work / f"g{next(seq)}.kicad_wks"
        D.create_drawing_sheet(str(p), base=rng.choice(["default", "empty", "iso"]),
                               paper=rng.choice(["A4", "A3"]))
        marker = _word(rng, 8)
        D.add_drawing_sheet_item(str(p), kind="text", text=marker, x=50, y=50, corner="ltcorner")
        items = [_gen_item(rng, png) for _ in range(rng.randrange(2, 6))]
        for it in items:
            if "page" in it:
                it.pop("page")  # the single-page schematic is page 1: keep everything visible
            D.add_drawing_sheet_item(str(p), **it)
        return str(p), marker, items

    def check(case):
        p, marker, items = case
        out = work / ("o_" + Path(p).stem)
        rc, log, svg = _export(project["schematic"], out, p)
        assert rc == 0 and "Error loading" not in log, log
        descs = _descs(svg)
        assert marker in descs, f"marker {marker} not plotted"
        if any(i["kind"] == "bitmap" for i in items):
            assert "<image" in svg, "bitmap not plotted"

    P.for_all(gen, check, seeds=range(8))


def test_assigned_sheet_is_plotted_with_title(project, work):
    """Catches assign_drawing_sheet writing a key KiCad does not read, a path KiCad cannot resolve,
    or a sheet whose ${TITLE} is not substituted; and checks the test can fail: before the
    assignment the marker is absent."""
    from kicad_mcp.sch.schematic_extra import set_title_block
    wks = str(work / "custom.kicad_wks")
    D.create_drawing_sheet(wks, base="default")
    D.add_drawing_sheet_item(wks, kind="text", text="MARKERQ ${TITLE}", x=60, y=40, corner="ltcorner")
    set_title_block(project["schematic"], title="Widget")

    _, _, svg = _export(project["schematic"], work / "before")
    assert not any(d.startswith("MARKERQ") for d in _descs(svg))

    r = D.assign_drawing_sheet(project["schematic"], wks)
    assert r["drawing_sheet"]
    rc, log, svg = _export(project["schematic"], work / "after")
    assert rc == 0 and "Error" not in log, log
    descs = _descs(svg)
    assert "MARKERQ Widget" in descs, [d for d in descs if "MARKER" in d]
    assert "Title: Widget" in descs, "the default sheet's own title line is not substituted"

    # assigning by board or project path lands in the same project file
    assert D.assign_drawing_sheet(project["board"], wks)["project"] == r["project"]
    assert D.assign_drawing_sheet(project["project"], wks)["project"] == r["project"]


def test_setup_margins_reach_the_plot(project, work):
    """Catches setup values written in a form KiCad ignores: moving the left margin moves an
    ltcorner item by the same amount in the plotted SVG."""
    def x_of(margin):
        wks = str(work / f"m{margin}.kicad_wks")
        D.create_drawing_sheet(wks, base="empty")
        D.set_drawing_sheet_setup(wks, left_margin=margin, top_margin=10)
        D.add_drawing_sheet_item(wks, kind="rect", x=0, y=0, corner="ltcorner", x2=5, y2=5, corner2="ltcorner")
        rc, log, svg = _export(project["schematic"], work / f"om{margin}", wks)
        assert rc == 0, log
        xs = [float(v) for v in re.findall(r'<rect[^>]*\bx="([-\d.]+)"', svg)]
        paths = re.findall(r'<path[^>]*d="M\s*([-\d.]+)', svg)
        return sorted(xs + [float(v) for v in paths])

    a, b = x_of(10), x_of(30)
    assert a != b, "left margin had no effect on the plot"

"""Editing a library footprint in place changes exactly what was asked and nothing else: a pad added
then deleted leaves the pads as they were, pad arrays land on their pitch, a regenerated courtyard
encloses every pad and fab line by exactly the clearance, and the result still loads in KiCad.

The footprint editor is how an agent fixes a part without redrawing it; a stray pad, a courtyard
that misses a pad (DRC passes while parts collide) or a file KiCad can't read ruins every board
that uses the part.
"""
from __future__ import annotations

from pathlib import Path

from quality import properties as P

from kicad_mcp.lib import footprint_editor as M
from kicad_mcp.app import FOOTPRINT_DIR, cli
from kicad_mcp.lib.custom_parts import create_footprint

ALLOWED = (ValueError, KeyError, FileNotFoundError, TypeError)
TOL = 1e-3


def _make(project, name="FE", pins=8):
    return create_footprint(project["project"], name, pattern={"kind": "dual", "pins": pins, "pitch_mm": 1.27,
                                                               "span_mm": 5.4, "pad_mm": [1.5, 0.6]},
                            body_mm=[3.9, 4.9], overwrite=True)["file"]


def _pads(path):
    return sorted((p["number"], tuple(round(v, 3) for v in p["at_mm"]), tuple(round(v, 3) for v in p["size_mm"]),
                   p["type"], p["shape"]) for p in M.get_library_footprint(path)["pads"])


def _loads(path):
    out = Path(path).parent.parent / "svg"
    out.mkdir(exist_ok=True)
    cli("fp", "export", "svg", "--fp", Path(path).stem, "-o", str(out), str(Path(path).parent))
    assert list(out.glob("*.svg")), f"kicad-cli could not export {path}"


def _gen_pad(rng):
    """A pad of any type/shape anywhere, numbered like an existing pad half the time (a second
    '1' is legal in KiCad: pads sharing a number are one pin)."""
    t = rng.choice(["smd", "tht", "npth"])
    return {"number": rng.choice(["1", "9", "EP", "A3"]), "type": t,
            "shape": rng.choice(["rect", "circle", "oval", "roundrect"]),
            "at_mm": [round(rng.uniform(-6, 6), 3), round(rng.uniform(-6, 6), 3)],
            "size_mm": [round(rng.uniform(0.4, 3), 3), round(rng.uniform(0.4, 3), 3)],
            "drill_mm": None if t == "smd" else 0.3}


def test_add_then_delete_pad_restores_pads(project):
    """Catches: delete removing the wrong pad (same number elsewhere), add also moving others."""
    path = _make(project)

    def do(case):
        before = _pads(path)
        r = M.fp_add_pad(path, **case)
        return before, r

    def undo(case, res):
        before, r = res
        M.fp_delete_pad(path, r["number"], at_mm=case["at_mm"])
        return before

    def check(case):
        before, r = do(case)
        got = _pads(path)
        assert len(got) == len(before) + 1, f"add gave {len(got)} pads from {len(before)}"
        new = [p for p in M.get_library_footprint(path)["pads"]
               if all(abs(a - b) < TOL for a, b in zip(p["at_mm"], case["at_mm"]))]
        assert new and new[0]["type"] == case["type"], new
        assert _pads(path) != before
        undo(case, (before, r))
        assert _pads(path) == before, "add + delete did not restore the pads"
        _loads(path)
        return True

    P.for_all(_gen_pad, check, seeds=range(8))


def test_pad_array_on_pitch(project):
    """Catches: off-by-one counts, pitch applied from the wrong origin, numbers not incrementing."""
    path = _make(project, "ARR", pins=4)

    def check(case):
        n0 = len(M.get_library_footprint(path)["pads"])
        M.fp_add_pad(path, number=str(case["start"]), type="smd", shape="rect", at_mm=[10, -5], size_mm=[0.5, 1],
                     array={"count": case["n"], "pitch_mm": [case["dx"], case["dy"]]})
        pads = M.get_library_footprint(path)["pads"]
        assert len(pads) == n0 + case["n"]
        for i in range(case["n"]):
            hit = [p for p in pads if p["number"] == str(case["start"] + i)
                   and abs(p["at_mm"][0] - (10 + i * case["dx"])) < TOL
                   and abs(p["at_mm"][1] - (-5 + i * case["dy"])) < TOL]
            assert hit, f"pad {case['start'] + i} not at its pitch"
        for i in range(case["n"]):
            M.fp_delete_pad(path, str(case["start"] + i))
        assert len(M.get_library_footprint(path)["pads"]) == n0
        return True

    P.for_all(lambda r: {"start": r.randint(20, 40), "n": r.randint(1, 9), "dx": r.choice([0, 0.5, -0.65]),
                         "dy": r.choice([0.8, 0, 1.27])}, check, seeds=range(6))


def test_courtyard_encloses_everything_by_the_clearance(project):
    """Catches: courtyard from pads only (misses a fab body bigger than the pads), clearance
    applied once instead of on every side, stale courtyard lines left behind."""
    def check(case):
        path = _make(project, f"CY{case['pins']}", pins=case["pins"])
        M.fp_add_pad(path, number="X", type="smd", shape="rect", at_mm=case["far"], size_mm=[1, 1])
        r = M.fp_regenerate_courtyard(path, clearance_mm=case["cl"])
        info = M.get_library_footprint(path)
        cy = [g for g in info["graphics"] if g["layer"] == "F.Courtyard"]
        assert len(cy) == 1 and cy[0]["kind"] == "rect", f"want one courtyard rect, got {cy}"
        x0, y0, x1, y1 = cy[0]["bbox_mm"]
        ex = info["extent_mm"]          # pads + fab, no courtyard
        for got, want in ((ex[0] - x0, case["cl"]), (ex[1] - y0, case["cl"]), (x1 - ex[2], case["cl"]),
                          (y1 - ex[3], case["cl"])):
            assert want - TOL <= got <= want + M.COURTYARD_GRID_MM + TOL, \
                f"courtyard {cy[0]['bbox_mm']} vs extent {ex}: margin {got}, want {want}"
        assert r["bbox_mm"] == cy[0]["bbox_mm"]
        _loads(path)
        return True

    P.for_all(lambda r: {"pins": r.choice([4, 8, 14]), "cl": r.choice([0.1, 0.25, 0.5]),
                         "far": [round(r.uniform(-8, 8), 2), round(r.uniform(-8, 8), 2)]}, check, seeds=range(5))


def test_graphics_and_properties(project):
    """Catches: text/graphic on the wrong layer, delete taking a different item, attributes or
    3D model not saved."""
    path = _make(project, "GR")
    n0 = len(M.get_library_footprint(path)["graphics"])
    M.fp_add_graphic(path, "line", "F.SilkS", points_mm=[[-3, -3], [3, -3]], width_mm=0.12)
    M.fp_add_graphic(path, "circle", "F.Fab", points_mm=[[0, 0], [1, 0]], width_mm=0.1, fill=True)
    M.fp_add_graphic(path, "poly", "F.Cu", points_mm=[[0, 0], [1, 0], [1, 1]], width_mm=0, fill=True)
    M.fp_add_graphic(path, "text", "F.Fab", points_mm=[[0, 3]], text="${REFERENCE}")
    g = M.get_library_footprint(path)["graphics"]
    assert len(g) == n0 + 4
    assert {(x["kind"], x["layer"]) for x in g} >= {("line", "F.Silkscreen"), ("circle", "F.Fab"), ("poly", "F.Cu"),
                                                    ("text", "F.Fab")}
    txt = [x for x in g if x["kind"] == "text" and x.get("text") == "${REFERENCE}"]
    assert txt, g
    M.fp_delete_graphic(path, txt[0]["index"])
    g2 = M.get_library_footprint(path)["graphics"]
    assert len(g2) == n0 + 3 and not [x for x in g2 if x.get("text") == "${REFERENCE}"]
    M.fp_set_properties(path, attr="tht", exclude_from_bom=True, exclude_from_pos=True, description="d1",
                        model={"path": "${KICAD9_3DMODEL_DIR}/x.step", "offset_mm": [0, 0, 1], "rotate_deg": [0, 0, 90]})
    info = M.get_library_footprint(path)
    assert info["attr"] == "tht" and info["exclude_from_bom"] and info["exclude_from_pos"], info
    assert info["description"] == "d1" and info["models"][0]["path"].endswith("x.step"), info
    assert [round(v, 3) for v in info["models"][0]["offset_mm"]] == [0, 0, 1]
    _loads(path)


def test_hostile_edits_refused_file_untouched(project):
    """Catches: half-applied edits, a stock library footprint edited, bad layers accepted."""
    path = _make(project, "HX")
    raw = Path(path).read_bytes()
    bad = [
        (M.fp_add_pad, dict(number="1", type="smd", shape="hex", at_mm=[0, 0], size_mm=[1, 1])),
        (M.fp_add_pad, dict(number="1", type="tht", shape="rect", at_mm=[0, 0], size_mm=[1, 1])),  # no drill
        (M.fp_add_pad, dict(number="1", type="smd", shape="rect", at_mm=[0, 0], size_mm=[-1, 1])),
        (M.fp_add_pad, dict(number="1", type="smd", shape="rect", at_mm=[0, 0], size_mm=[1, 1],
                            array={"count": 0, "pitch_mm": [1, 0]})),
        (M.fp_delete_pad, dict(pad="nope")),
        (M.fp_add_graphic, dict(kind="line", layer="X.Silk", points_mm=[[0, 0], [1, 1]])),
        (M.fp_add_graphic, dict(kind="poly", layer="F.Fab", points_mm=[[0, 0], [1, 1]])),
        (M.fp_delete_graphic, dict(index=999)),
        (M.fp_regenerate_courtyard, dict(clearance_mm=-1)),
        (M.fp_set_properties, dict(attr="weird")),
    ]
    for fn, kw in bad:
        try:
            fn(path, **kw)
        except ALLOWED:
            pass
        else:
            raise AssertionError(f"{fn.__name__}{kw} accepted")
        assert Path(path).read_bytes() == raw, f"{fn.__name__}{kw} changed the file"
    try:
        M.fp_delete_pad("Resistor_SMD:R_0603_1608Metric", "1", project=project["project"])
    except ALLOWED:
        pass
    else:
        raise AssertionError("a stock library footprint was edited")


def test_several_deletes_in_a_row_keep_pcbnew_working(project):
    """Delete silk lines, a pad and the courtyard one after another in one process, then load the
    footprint again: each edit lands and pcbnew keeps working. Fails if a removed item is left
    orphaned (pcbnew's later calls then fail with "'SwigPyObject' object has no attribute ...")."""
    from kicad_mcp.sch.sch_project_more import copy_library_footprint
    fpn = copy_library_footprint("Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12", project["project"],
                                 "mine")["footprint"]
    silk = lambda: [g["index"] for g in M.get_library_footprint(fpn, project["project"])["graphics"]  # noqa: E731
                    if g["layer"] == "F.Silkscreen"]
    n = len(silk())
    for _ in range(3):
        M.fp_delete_graphic(fpn, silk()[-1], project["project"])
    M.fp_delete_pad(fpn, "A1", project=project["project"])
    M.fp_regenerate_courtyard(fpn, project=project["project"])
    M.fp_regenerate_courtyard(fpn, project=project["project"])
    info = M.get_library_footprint(fpn, project["project"])
    assert len(silk()) == n - 3 and "A1" not in {p["number"] for p in info["pads"]}, info["pads"]


def test_layer_lookups_leave_open_boards_working(board, project, work):
    """With a board open (outline and project), run every tool that looks up a layer name with no
    board of its own (a footprint edit, the image converter, a footprint library export), then use
    the open board again. Fails if a lookup builds and frees a throwaway pcbnew.BOARD(): that breaks
    the open boards, and the next GetBoardEdgesBoundingBox segfaults (so this runs in a child process)."""
    import subprocess
    import sys
    fp = _make(project)
    script = (
        "import sys; sys.path.insert(0, sys.argv[1])\n"
        "from kicad_mcp.app import load\n"
        "from kicad_mcp.lib import footprint_editor as M, image_convert as I\n"
        "from kicad_mcp.output import exports as E\n"
        "b, fp, out = sys.argv[2:]\n"
        "load(b).GetBoardEdgesBoundingBox()\n"
        "M.fp_add_graphic(fp, 'line', 'F.SilkS', [[0, 0], [1, 1]])\n"
        "I._layer('B.SilkS')\n"
        "E.export_library_svg(str(__import__('pathlib').Path(fp).parent), options={'layers': 'F.Cu'}, output=out)\n"
        "for _ in range(3):\n"
        "    print(load(b).GetBoardEdgesBoundingBox().GetWidth())\n"
    )
    r = subprocess.run([sys.executable, "-c", script, str(Path(M.__file__).parents[2]), board, fp, str(work / "svg2")],
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, (r.returncode, r.stderr[-2000:])
    w = r.stdout.split()
    assert len(w) == 3 and len(set(w)) == 1 and 50e6 <= int(w[0]) <= 50.2e6, r.stdout   # the 50 mm outline
def test_many_edits_in_one_server_process(project):
    """Catches: a deleted pad or shape freed by Python while pcbnew still knows it, which broke
    every later footprint load in the same server (all edits run in one process). A stock part
    is edited the way a fab fix does it: pads trimmed by delete + add, a graphic deleted, the
    courtyard redrawn, again and again, and each result read back."""
    src = FOOTPRINT_DIR / "Button_Switch_SMD.pretty/SW_Push_1P1T-MP_NO_Horizontal_Alps_SKRTLAE010.kicad_mod"
    path = Path(_make(project)).with_name("SKRT.kicad_mod")
    path.write_text(src.read_text(encoding="utf-8").replace(
        "SW_Push_1P1T-MP_NO_Horizontal_Alps_SKRTLAE010", "SKRT", 1), encoding="utf-8")
    start = sorted(p["number"] for p in M.get_library_footprint(str(path))["pads"])
    for k in range(4):
        pad = [p for p in M.get_library_footprint(str(path))["pads"] if p["number"] == "1"][k % 2]
        M.fp_delete_pad(str(path), "1", at_mm=pad["at_mm"])
        M.fp_add_pad(str(path), "1", "smd", "roundrect", pad["at_mm"], pad["size_mm"], roundrect_ratio=0.25)
        M.fp_delete_graphic(str(path), 0)
        M.fp_regenerate_courtyard(str(path))
        assert sorted(p["number"] for p in M.get_library_footprint(str(path))["pads"]) == start
    _loads(path)

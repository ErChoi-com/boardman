"""3D model assignments and the board stackup survive a save and a fresh load exactly as they were
set, and the board still passes through kicad-cli afterwards.

3D models go through pcbnew (FOOTPRINT.Models()), so the risk is an edit that only lives in the
cached board, or that touches the wrong model when a footprint has several. KiCad 10's pcbnew
exposes no stackup API to Python, so the stackup is written as text into (setup (stackup ...));
the risks there are a stackup that disagrees with the copper layer count, a board thickness that
no longer matches the layers, and a file pcbnew refuses to read.
"""
from __future__ import annotations

import math
import re
import subprocess
from pathlib import Path

import pcbnew
import pytest
from quality import properties as P

import kicad_mcp  # noqa: F401  (registers every tool)
from kicad_mcp import app
from kicad_mcp.pcb import pcb_models_stackup as M
from kicad_mcp.pcb.board import place_footprint
from kicad_mcp.app import KICAD_CLI

ALLOWED = (ValueError, KeyError, FileNotFoundError)


def _cli(*args):
    r = subprocess.run([str(KICAD_CLI), *args], capture_output=True, text=True, timeout=180,
                       stdin=subprocess.DEVNULL)
    assert r.returncode == 0, f"kicad-cli {args[:3]} failed ({r.returncode}): {r.stdout}{r.stderr}"


def _drc_runs(board):
    _cli("pcb", "drc", "-o", str(Path(board).with_suffix(".drc.rpt")), board)


def _fresh(board):
    """Read back from disk, not from the board cache."""
    app.forget()
    return board


def _models(board, ref):
    return next(f for f in M.list_3d_models(_fresh(board), ref) if f["ref"] == ref)["models"]


# ----------------------------------------------------------------------------- 3D models
def _gen_model(rng):
    r = lambda lo, hi: round(rng.uniform(lo, hi), 3)
    return {"ref": rng.choice(["R1", "U1"]),
            "path": rng.choice(["${KICAD10_3DMODEL_DIR}/Resistor_SMD.3dshapes/R_0603_1608Metric.step",
                                "${KIPRJMOD}/models/part.step", "C:/models/x y.wrl", "models/odd\"quote.step"]),
            "offset_mm": [r(-10, 10), r(-10, 10), r(-5, 5)],
            "rotation_deg": [r(-180, 180), r(-180, 180), r(-180, 180)],
            "scale": [r(0.1, 3), r(0.1, 3), r(0.1, 3)],
            "show": rng.random() < 0.8, "opacity": r(0, 1),
            "mode": rng.choice(["add", "replace", "edit0"])}


def _board_with_parts(board):
    place_footprint(board, "Resistor_SMD:R_0805_2012Metric", "R1", "10k", 110, 110)
    place_footprint(board, "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "U1", "IC", 130, 120)
    return board


def test_3d_model_round_trip(board):
    """What set_3d_model writes, list_3d_models reads back after a fresh load from disk."""
    _board_with_parts(board)

    def enc(case):
        c = dict(case)
        mode = c.pop("mode")
        ref = c.pop("ref")
        if mode == "edit0" and _models(board, ref):
            out = M.set_3d_model(board, ref, index=0, **c)
            idx = 0
        else:
            out = M.set_3d_model(board, ref, replace=(mode == "replace"), **c)
            idx = len(out["models"]) - 1
        return ref, idx

    def dec(key):
        ref, idx = key
        m = _models(board, ref)[idx]
        return m

    def eq(m, case):
        close = lambda a, b: all(math.isclose(x, y, abs_tol=1e-3) for x, y in zip(a, b))
        return (m["path"] == case["path"] and close(m["offset_mm"], case["offset_mm"])
                and close(m["rotation_deg"], case["rotation_deg"]) and close(m["scale"], case["scale"])
                and m["show"] == case["show"] and math.isclose(m["opacity"], case["opacity"], abs_tol=1e-3))

    P.round_trip(enc, dec, _gen_model, eq=eq, seeds=range(25))
    _drc_runs(board)


def test_3d_model_remove_undoes_add(board):
    """Adding a model and removing it by index leaves the footprint's model list as it was."""
    _board_with_parts(board)
    snap = lambda _: (_models(board, "R1"), _models(board, "U1"))

    def do(state, case):
        c = dict(case)
        c.pop("mode")
        ref = c.pop("ref")
        out = M.set_3d_model(board, ref, **c)
        return ref, len(out["models"]) - 1

    def undo(state, key):
        M.remove_3d_model(board, key[0], index=key[1])

    P.undoes(do, undo, lambda rng: (None, _gen_model(rng)), snapshot=snap, seeds=range(15))
    lib = _models(board, "R1")
    assert len(lib) == 1 and "R_0805" in lib[0]["path"], "the library model must survive"


def test_3d_models_refuse_hostile_input(board):
    _board_with_parts(board)
    bad = [{"ref": "R9", "path": "a.step"}, {"ref": "R1"}, {"ref": "R1", "path": ""}, {"ref": "R1", "path": "a\nb.step"},
           {"ref": "R1", "path": "a.step", "offset_mm": [1, 2]}, {"ref": "R1", "path": "a.step", "offset_mm": [1, 2, "z"]},
           {"ref": "R1", "path": "a.step", "offset_mm": [float("nan"), 0, 0]},
           {"ref": "R1", "path": "a.step", "scale": [0, 1, 1]}, {"ref": "R1", "path": "a.step", "scale": [1e9, 1, 1]},
           {"ref": "R1", "path": "a.step", "opacity": 2}, {"ref": "R1", "index": 7, "show": False},
           {"ref": "R1", "index": -1, "show": False}, {"ref": "R1", "index": "0", "show": False},
           {"ref": "R1", "path": "a.step", "rotation_deg": [0, 0]}, {"ref": "R1", "path": "a.step", "show": "yes"},
           {"rm": "R1", "index": 9}, {"rm": "R9"}, {"rm": "R1", "index": 1.5}, {"list": "R9"}]
    before = Path(board).read_bytes()

    def f(case):
        c = dict(case)
        if "rm" in c:
            return M.remove_3d_model(board, c.pop("rm"), **c)
        if "list" in c:
            return M.list_3d_models(board, c["list"])
        return M.set_3d_model(board, **c)

    P.never_crashes(f, lambda rng: rng.choice(bad), allowed=ALLOWED, seeds=range(60))
    assert Path(board).read_bytes() == before, "a refused call must not change the board"
    P.never_crashes(lambda p: M.list_3d_models(p), lambda rng: rng.choice(["", "nope.kicad_pcb"]), allowed=ALLOWED,
                    seeds=range(4))


# ----------------------------------------------------------------------------- stackup
def _gen_stackup(rng):
    n = rng.choice([2, 4, 6, 8, None])
    count = n or 2
    edits = []
    for i in rng.sample(range(1, count), rng.randint(0, count - 1)):
        e = {"index": i}
        if rng.random() < 0.8:
            e["thickness_mm"] = round(rng.uniform(0.05, 0.8), 3)
        if rng.random() < 0.5:
            e["material"] = rng.choice(["FR4", "Rogers 4350B", "Polyimide"])
        if rng.random() < 0.4:
            e["epsilon_r"] = round(rng.uniform(2, 6), 2)
        if rng.random() < 0.3:
            e["loss_tangent"] = round(rng.uniform(0, 0.03), 4)
        if rng.random() < 0.3:
            e["type"] = rng.choice(["core", "prepreg"])
        edits.append(e)
    case = {"copper_layers": n, "dielectrics": edits or None}
    if rng.random() < 0.3:
        case["copper_thickness_mm"] = rng.choice([0.018, 0.035, 0.07])
    if rng.random() < 0.3:
        case["copper_finish"] = rng.choice(["ENIG", "HAL lead-free", "None"])
    if not any(case.values()):
        return P.SKIP
    return case


def test_stackup_postcondition(board):
    """After set_stackup, a fresh pcbnew load has the copper count asked for, the stack has one
    dielectric between each pair of copper layers with the edited values, and the board thickness
    equals the sum of the layers."""
    state = {"n": 2}

    def f(case):
        if case["copper_layers"]:
            state["n"] = case["copper_layers"]
        else:
            case = dict(case, dielectrics=[e for e in (case["dielectrics"] or []) if e["index"] < state["n"]] or None)
        args = {k: v for k, v in case.items() if v is not None}
        out = M.set_stackup(board, **(args or {"copper_layers": state["n"]}))
        return case, out

    def holds(_, res):
        case, out = res
        n = state["n"]
        st = M.get_stackup_layers(_fresh(board))
        b = pcbnew.LoadBoard(board)
        assert b.GetCopperLayerCount() == n, (b.GetCopperLayerCount(), n)
        cu = [l for l in st["layers"] if l["type"] == "copper"]
        di = [l for l in st["layers"] if l["type"] in ("core", "prepreg")]
        assert [l["name"] for l in cu] == ["F.Cu"] + [f"In{i}.Cu" for i in range(1, n - 1)] + ["B.Cu"], cu
        assert len(di) == n - 1, di
        order = [l["type"] == "copper" for l in st["layers"] if l["type"] in ("copper", "core", "prepreg")]
        assert order == [i % 2 == 0 for i in range(2 * n - 1)], "copper and dielectric must alternate"
        for e in case["dielectrics"] or []:
            d = di[e["index"] - 1]
            for k in ("thickness_mm", "material", "epsilon_r", "loss_tangent", "type"):
                if k in e:
                    assert d[k] == e[k] if isinstance(e[k], str) else math.isclose(d[k], e[k], abs_tol=1e-6), (k, d, e)
        if case.get("copper_thickness_mm"):
            assert all(math.isclose(l["thickness_mm"], case["copper_thickness_mm"]) for l in cu)
        if case.get("copper_finish"):
            assert st["copper_finish"] == case["copper_finish"]
        total = sum(l.get("thickness_mm") or 0 for l in st["layers"])
        assert math.isclose(st["board_thickness_mm"], total, abs_tol=1e-4), (st["board_thickness_mm"], total)
        assert math.isclose(pcbnew.ToMM(b.GetDesignSettings().GetBoardThickness()), total, abs_tol=1e-3)
        assert out["board_thickness_mm"] == st["board_thickness_mm"]

    P.postcondition(f, _gen_stackup, holds, seeds=range(12))
    _drc_runs(board)


def test_stackup_survives_other_tools_saving(board):
    """A stackup written as text is what pcbnew writes back when another tool saves the board."""
    from kicad_mcp.pcb.board import move_footprint
    _board_with_parts(board)

    def f(case):
        M.set_stackup(board, **{k: v for k, v in case.items() if v is not None})
        before = M.get_stackup_layers(board)
        move_footprint(board, "R1", 112, 111)
        app.forget()
        return before, M.get_stackup_layers(board)

    def holds(_, res):
        before, after = res
        assert after["has_stackup"], "pcbnew dropped the stackup"
        strip = lambda st: [{k: v for k, v in l.items() if k != "color"} for l in st["layers"]]
        assert strip(after) == strip(before), (before, after)
        assert after["copper_finish"] == before["copper_finish"]
        assert math.isclose(after["board_thickness_mm"], before["board_thickness_mm"], abs_tol=1e-6)

    P.postcondition(f, _gen_stackup, holds, seeds=range(8))


def test_stackup_is_idempotent(board):
    """Setting the same stackup twice leaves the board file as the first time."""
    snap = lambda _: Path(board).read_text(encoding="utf-8")
    P.idempotent_in_place(lambda c: M.set_stackup(board, **{k: v for k, v in c.items() if v is not None}),
                          _gen_stackup, observe=snap, same_result=True, seeds=range(6))


def test_stackup_keeps_footprints_and_tracks(board):
    """Changing the stackup moves nothing: footprints keep their place and models."""
    _board_with_parts(board)
    M.set_3d_model(board, "U1", "${KIPRJMOD}/u1.step", offset_mm=[0, 0, 1])
    before = [(f["ref"], f["models"]) for f in M.list_3d_models(_fresh(board))]
    pos = {f.GetReference(): (f.GetPosition().x, f.GetPosition().y) for f in app.load(board).GetFootprints()}
    M.set_stackup(board, copper_layers=4, dielectrics=[{"index": 2, "thickness_mm": 0.2}])
    assert [(f["ref"], f["models"]) for f in M.list_3d_models(_fresh(board))] == before
    assert {f.GetReference(): (f.GetPosition().x, f.GetPosition().y) for f in app.load(board).GetFootprints()} == pos
    _drc_runs(board)


def test_stackup_refuses_hostile_input(board):
    bad = [{"copper_layers": 3}, {"copper_layers": 0}, {"copper_layers": 34}, {"copper_layers": "4"},
           {"dielectrics": [{"index": 0, "thickness_mm": 0.1}]}, {"dielectrics": [{"index": 5, "thickness_mm": 0.1}]},
           {"dielectrics": [{"index": 1, "thickness_mm": -1}]}, {"dielectrics": [{"index": 1, "thickness_mm": 50}]},
           {"dielectrics": [{"index": 1, "material": ""}]}, {"dielectrics": [{"index": 1, "material": "a\nb"}]},
           {"dielectrics": [{"index": 1, "epsilon_r": 0}]}, {"dielectrics": [{"index": 1, "type": "air"}]},
           {"dielectrics": [{"index": 1, "colour": "red"}]}, {"dielectrics": "thick"}, {"dielectrics": [None]},
           {"copper_thickness_mm": 0}, {"copper_finish": "x\ny"}, {}]
    before = Path(board).read_bytes()
    P.never_crashes(lambda c: M.set_stackup(board, **c), lambda rng: rng.choice(bad), allowed=ALLOWED, seeds=range(50))
    assert Path(board).read_bytes() == before, "a refused call must not change the board"
    P.never_crashes(lambda p: M.get_stackup_layers(p), lambda rng: rng.choice(["", "nope.kicad_pcb"]), allowed=ALLOWED,
                    seeds=range(4))


def test_get_stackup_agrees_with_the_file(board):
    """The older get_stackup tool (pcb_extra) reads the same stack as get_stackup_layers: no
    layers_error, the same layers in order, and the copper count set by set_stackup."""
    from kicad_mcp.pcb.pcb_extra import get_stackup

    def run(c):
        M.set_stackup(board, **{k: v for k, v in c.items() if v is not None})
        app.forget(board)
        return get_stackup(board), M.get_stackup_layers(board)

    def holds(c, out):
        old, new = out
        assert "layers_error" not in old, f"get_stackup failed: {old['layers_error']}"
        assert [l["name"] for l in old["layers"]] == [l["name"] for l in new["layers"]], (old, new)
        assert old["copper_layers"] == sum(1 for l in new["layers"] if l["type"] == "copper"), (old, new)
        return True

    P.postcondition(run, _gen_stackup, holds, seeds=range(10))


def test_check_3d_models_names_each_part_drawn_without_a_body(board):
    """check_3d_models names the parts a 3D render would draw bare: no model, model files that don't
    resolve, or only hidden models. A part with one model file present passes, and neither a
    board-only footprint nor a mounting hole (out of the BOM, no model) is a part. render_3d reports the same list."""
    from kicad_mcp.output.exports import render_3d
    for i, ref in enumerate(("R1", "R2", "R3", "R4", "R5", "R6")):
        place_footprint(board, "Resistor_SMD:R_0805_2012Metric", ref, "10k", 110 + 5 * i, 110)
    model = Path(board).parent / "models" / "r.step"
    model.parent.mkdir()
    model.write_text("ISO-10303-21;", encoding="utf-8")
    here, gone = "${KIPRJMOD}/models/r.step", "${KIPRJMOD}/models/gone.step"
    M.set_3d_model(board, "R1", path=here, replace=True)
    M.set_3d_model(board, "R2", path=gone, replace=True)
    M.remove_3d_model(board, "R3")
    M.set_3d_model(board, "R4", path=here, show=False, replace=True)
    M.set_3d_model(board, "R5", path=gone, replace=True)
    M.set_3d_model(board, "R5", path=here)                   # one of two files present is enough
    M.remove_3d_model(board, "R6")
    b = app.load(board)
    r6 = app.find_fp(b, "R6")
    r6.SetAttributes(r6.GetAttributes() | pcbnew.FP_BOARD_ONLY)
    app.save(b, board)
    place_footprint(board, "MountingHole:MountingHole_3.2mm_M3", "H1", "", 150, 130)
    r = M.check_3d_models(_fresh(board))
    # resolved, as the tool names it: Windows' temp folder can be a short path (RUNNER~1)
    want = {"R2": f"no 3D model file at {Path(board).resolve().parent / 'models' / 'gone.step'}",
            "R3": "no 3D model", "R4": "its 3D models are hidden"}
    assert not r["passed"] and r["parts"] == 5, r
    assert {m["ref"]: m["why"] for m in r["missing"]} == want, r
    assert all(m["footprint"] == "Resistor_SMD:R_0805_2012Metric" for m in r["missing"]), r
    out = render_3d(board, width=64, height=64, output=str(Path(board).parent / "r.png"))
    assert out["parts_without_3d_model"] == r["missing"], out
    for ref in ("R2", "R3", "R4"):
        M.set_3d_model(board, ref, path=here, replace=True)
    assert M.check_3d_models(_fresh(board)) == {"passed": True, "parts": 5, "missing": []}
    assert "parts_without_3d_model" not in render_3d(board, width=64, height=64,
                                                     output=str(Path(board).parent / "r.png"))


# ------------------------------------------------------------------- dielectrics of several sheets
def _saved_stack(board, *dielectrics):
    """The board with these dielectric bodies, loaded and saved by KiCad: the stackup text is KiCad's own."""
    M.set_stackup(board, copper_layers=len(dielectrics) + 1)
    text = Path(board).read_text(encoding="utf-8")
    for i, body in enumerate(dielectrics, 1):
        s = text.index(f'(layer "dielectric {i}"')
        text = text[:s] + f'(layer "dielectric {i}" (type "core") {body})' + text[M.S.block_end(text, s):]
    Path(board).write_text(text, encoding="utf-8")
    pcbnew.SaveBoard(board, pcbnew.LoadBoard(board))
    app.forget()
    return Path(board).read_text(encoding="utf-8")


def _sheet(h, er, name="FR4"):
    return f'(thickness {h}) (material "{name}") (epsilon_r {er}) (loss_tangent 0.02)'


def test_every_sheet_of_a_dielectric_counts(board):
    """Mistake caught: only the first sheet read, so 0.1 mm + 1.2 mm is a 0.1 mm board and a 0.2 mm track is
    44.8 ohm where it is 130.6; a plain average of er; get_stackup_layers never showing the sheets."""
    from kicad_mcp.calc.calculators import board_stackup, calc_impedance, calc_width_for_impedance
    text = _saved_stack(board, _sheet(0.1, 4.5) + " addsublayer " + _sheet(1.2, 4.5))
    assert "addsublayer" in text
    d = next(s for s in board_stackup(board) if s["type"] == "dielectric")
    assert math.isclose(d["thickness_mm"], 1.3) and math.isclose(d["er"], 4.5), d
    z = calc_impedance(0.2, board_path=board, layer="F.Cu")
    assert math.isclose(z["height_mm"], 1.3) and abs(z["z0_ohm"] - 130.6) < 0.5, z
    assert "er_note" not in z and "assumed" not in z, z
    assert abs(calc_width_for_impedance(50, board_path=board, layer="F.Cu")["width_mm"] - 2.40) < 0.02

    _saved_stack(board, _sheet(0.2, 3.0, "PTFE") + " addsublayer " + _sheet(0.4, 6.0))
    z = calc_impedance(0.2, board_path=board, layer="F.Cu")
    assert math.isclose(z["er"], 4.5, abs_tol=1e-3) and "series" in z["er_note"], z      # 0.6 / (0.2/3 + 0.4/6), not 5
    lay = next(x for x in M.get_stackup_layers(board)["layers"] if x["name"] == "dielectric 1")
    assert [(x["thickness_mm"], x["epsilon_r"], x["material"]) for x in lay["sublayers"]] == \
        [(0.2, 3.0, "PTFE"), (0.4, 6.0, "FR4")], lay
    assert math.isclose(lay["thickness_mm"], 0.6) and math.isclose(lay["epsilon_r"], 4.5) and \
        lay["material"] == "PTFE + FR4", lay


def test_figures_the_stackup_leaves_out_are_said(board):
    """Mistake caught: 0.1 mm or er 4.5 taken for a missing figure without a word."""
    from kicad_mcp.calc.calculators import calc_impedance
    text = _saved_stack(board, _sheet(0.3, 4.2))       # KiCad writes both; another tool, or an old file, may not
    i = text.index('(layer "dielectric 1"')
    for gone, key in (("epsilon_r", "er"), ("thickness", "height_mm")):
        text = text[:i] + re.sub(rf"\({gone} [^)]*\)", "", text[i:], count=1)
        Path(board).write_text(text, encoding="utf-8")
        app.forget()
        z = calc_impedance(0.2, board_path=board, layer="F.Cu")
        assert z[key] == {"er": 4.5, "height_mm": 0.1}[key], z
        assert [x for x in z["assumed"] if "dielectric 1" in x and gone in x], z


def test_a_stackup_from_kicads_own_demo_board():
    """KiCad's demo with 4 layers: its prepregs are two sheets of 0.06813 mm."""
    from kicad_mcp.calc.calculators import layer_geometry
    demo = Path("/usr/share/kicad/demos/tiny_tapeout/tinytapeout-demo.kicad_pcb")
    if not demo.is_file():
        pytest.skip("KiCad's demos are not installed")
    lays = {x["name"]: x for x in M.get_stackup_layers(str(demo))["layers"]}
    assert len(lays["dielectric 1"]["sublayers"]) == 2 and math.isclose(lays["dielectric 1"]["thickness_mm"], 0.13626)
    g = layer_geometry(str(demo), "F.Cu")
    assert math.isclose(g["height_mm"], 0.13626) and math.isclose(g["er"], 4.3), g


def test_each_copper_layer_can_have_its_own_thickness(board):
    """Mistake caught: one figure for all copper, where a six-layer board has 0.035 mm outside and 0.0152 inside, so that
    an inner track's current, resistance and impedance are worked out from twice its copper."""
    out = M.set_stackup(board, copper_layers=6, copper_thickness_mm=[0.035, 0.0152, 0.0152, 0.0152, 0.0152, 0.035])
    assert [l["thickness_mm"] for l in out["layers"] if l["type"] == "copper"] == [0.035] + [0.0152] * 4 + [0.035]
    with pytest.raises(ValueError, match="lists 4 layers, the board has 6"):
        M.set_stackup(board, copper_thickness_mm=[0.035, 0.0152, 0.0152, 0.035])

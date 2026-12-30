"""render_3d names every footprint it draws without a body (model file missing on this machine, or
no model), and no footprint whose model resolves.

Why: four of a gamepad's main parts had model files the KiCad install lacked; render_3d answered ok
with no word, so the bare-pad picture was taken for the board (practice run F19).
"""
from __future__ import annotations

from pathlib import Path

import kicad_mcp  # noqa: F401
from kicad_mcp import app
from kicad_mcp.kicad import paths
from kicad_mcp.pcb.board import place_footprint
from kicad_mcp.output.exports import render_3d
from kicad_mcp.pcb.pcb_models_stackup import set_3d_model


def test_render_3d_lists_bare_footprints(board, work, kicads_models):
    """catches: a missing model file or a footprint with no model going unreported, a model that
    resolves (via ${KICAD10_3DMODEL_DIR}) reported as missing, or a bare mounting hole reported."""
    place_footprint(board, "Resistor_SMD:R_0805_2012Metric", "R1", "10k", 110, 110)   # model ships with KiCad
    place_footprint(board, "Resistor_SMD:R_0805_2012Metric", "R2", "10k", 120, 110)
    place_footprint(board, "Resistor_SMD:R_0805_2012Metric", "R3", "10k", 130, 110)
    set_3d_model(board, "R2", path="${KICAD10_3DMODEL_DIR}/Nowhere.3dshapes/missing_part.step", replace=True)
    set_3d_model(board, "R3", index=0, show=False)  # a hidden model is not drawn: nothing to report
    b = app.load(board)
    fp = next(f for f in b.GetFootprints() if f.GetReference() == "R1")
    assert len(fp.Models()) == 1
    place_footprint(board, "TestPoint:TestPoint_Pad_D1.0mm", "TP1", "TP", 140, 110)  # copper, no model at all
    # a bare NPTH hole has no body to draw: listing it would only bury the parts that do (practice run 12-17)
    place_footprint(board, "MountingHole:MountingHole_3.2mm_M3", "H1", "M3", 150, 110)
    out = render_3d(board, output=str(work / "r.png"), width=256, height=256)
    assert [m["ref"] for m in out.get("missing_3d_models", [])] == ["R2"], out
    assert out.get("no_3d_model") == ["TP1"], out
    assert "2 footprint" in out["warning"], out


def test_render_3d_quiet_when_every_model_resolves(board, work, kicads_models):
    place_footprint(board, "Resistor_SMD:R_0805_2012Metric", "R1", "10k", 110, 110)
    out = render_3d(board, output=str(work / "r.png"), width=256, height=256)
    assert "warning" not in out and "missing_3d_models" not in out, out


def test_path_variable_from_kicad_preferences(board, work, monkeypatch):
    """A model under a path variable set in KiCad's Preferences (kicad_common.json) resolves, as in
    KiCad; catches: only the process environment and the built-in defaults being read."""
    import json
    from kicad_mcp.pcb.pcb_models_stackup import list_3d_models
    (work / "cfg").mkdir()
    (work / "models").mkdir()
    (work / "models" / "part.step").write_text("ISO-10303-21;\n", encoding="utf-8")
    (work / "cfg" / "kicad_common.json").write_text(
        json.dumps({"environment": {"vars": {"MY_MODELS": str(work / "models")}}}), encoding="utf-8")
    monkeypatch.setattr(paths, "KICAD_CONFIG", work / "cfg")
    monkeypatch.delenv("MY_MODELS", raising=False)
    place_footprint(board, "Resistor_SMD:R_0805_2012Metric", "R1", "10k", 110, 110)
    set_3d_model(board, "R1", path="${MY_MODELS}/part.step", replace=True)
    m = list_3d_models(board, "R1")[0]["models"][0]
    assert m["exists"] and m["resolved"] == str(work / "models" / "part.step"), m


def test_create_3d_model_gives_bare_footprints_a_body(board, work):
    """catches: a footprint with no model (or a missing one) still drawn as bare pads after
    create_3d_model, the body not reaching every footprint of that kind, or a body sized off the
    footprint (it should fill the courtyard: ~2.4 x 1.6 mm for an 0805 when rotated or not)."""
    from kicad_mcp.pcb.pcb_models_stackup import create_3d_model, list_3d_models
    place_footprint(board, "MountingHole:MountingHole_3.2mm_M3", "H1", "M3", 110, 110)
    place_footprint(board, "MountingHole:MountingHole_3.2mm_M3", "H2", "M3", 130, 110)
    place_footprint(board, "Resistor_SMD:R_0805_2012Metric", "R1", "10k", 150, 110)
    set_3d_model(board, "R1", path="${KICAD10_3DMODEL_DIR}/Nowhere.3dshapes/gone.step", replace=True)
    out = create_3d_model(board, "H1", parts=[{"shape": "cylinder", "size_mm": [6, 6, 2], "color": "silver"},
                                              {"shape": "box", "size_mm": [2, 2, 1], "at_mm": [0, 0, 2]}])
    assert out["footprints"] == ["H1", "H2"], out
    assert Path(out["file"]).name == "MountingHole_MountingHole_3.2mm_M3.wrl", out   # library in the name
    r = create_3d_model(board, "R1", height_mm=0.6, color=[0.2, 0.3, 0.4])
    body = Path(r["file"]).read_text(encoding="utf-8").split("point [")[1].split("]")[0]
    pts = [float(v) * 2.54 for v in body.replace(",", " ").split()]
    xs, ys, zs = pts[0::3], pts[1::3], pts[2::3]
    assert 2.2 < max(xs) - min(xs) < 3.5 and 1.2 < max(ys) - min(ys) < 2.2 and abs(max(zs) - 0.6) < 1e-3, (xs, ys, zs)
    assert all(m["exists"] for f in list_3d_models(board) for m in f["models"]), list_3d_models(board)
    res = render_3d(board, output=str(work / "r.png"), width=256, height=256)
    assert "warning" not in res, res
    for bad in ({"shape": "cone", "size_mm": [1, 1, 1]}, {"shape": "box", "size_mm": [1, 1]},
                {"shape": "box", "size_mm": [1, 1, 1], "colour": "red"}):
        try:
            create_3d_model(board, "H1", parts=[bad])
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad}")


def test_a_body_made_for_a_project_footprint_reaches_copies_placed_later(project, work):
    """catches: the body set only on the board's footprints, so the next copy that sync places comes
    from the library bare. Why: a gamepad's second thumbstick, added later, rendered as bare pads."""
    from kicad_mcp.pcb.board import set_board_outline
    from kicad_mcp.lib.custom_parts import create_footprint
    from kicad_mcp.pcb.pcb_models_stackup import create_3d_model, list_3d_models
    board = project["board"]
    set_board_outline(board, 100, 100, 50, 40)
    made = create_footprint(project["project"], "Stick", pattern={"kind": "row", "pins": 2, "pitch_mm": 2.54,
                                                                  "pad_mm": [1.7, 1.7], "drill_mm": 1.0},
                            body_mm=[6, 6], datasheet="test drawing")
    place_footprint(board, made["footprint"], "U1", "stick", 110, 110)
    out = create_3d_model(board, "U1", height_mm=5)
    assert out.get("library_footprint", "").endswith("Stick.kicad_mod"), out
    place_footprint(board, made["footprint"], "U2", "stick", 130, 110)
    later = {f["ref"]: [m["path"] for m in f["models"]] for f in list_3d_models(board)}
    assert later["U2"] == [out["path"]], later

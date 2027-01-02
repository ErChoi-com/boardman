"""An order package can only ship the board as it is now, and only footprints taken from a drawing.

Found building the run-1 gamepad: its JLCPCB zip came from the board before it was widened from
140 to 160 mm, and its thumbstick footprint was guessed ("VERIFY against datasheet"), yet
check_board passed and fab_package exported it. Now fab_package records the board's hash and
check_board flags a package made from another version of the board, and both refuse a footprint
from the project's own library that names no datasheet.
"""
from __future__ import annotations

import json
from pathlib import Path

import pcbnew

import kicad_mcp  # noqa: F401
from kicad_mcp.lib import custom_parts as CP
from kicad_mcp.checks import design_check as DC
from kicad_mcp.output import fab as F
from kicad_mcp.app import load, load_footprint

PADS = [{"number": "1", "x_mm": -1.27, "y_mm": 0, "w_mm": 1.6, "h_mm": 1.6, "type": "tht", "drill_mm": 0.9},
        {"number": "2", "x_mm": 1.27, "y_mm": 0, "w_mm": 1.6, "h_mm": 1.6, "type": "tht", "drill_mm": 0.9}]
SCH = ('(kicad_sch (version 20250114) (generator "eeschema") (uuid "0b6f4a43-6a4c-4d5e-9c39-2f3a1e5b7c11") '
       '(paper "A4") (lib_symbols) (sheet_instances (path "/" (page "1"))))\n')


def _call(tool, *a, **k):
    return getattr(tool, "fn", tool)(*a, **k)


def _project(work: Path, datasheet: str) -> Path:
    (work / "p.kicad_pro").write_text("{}\n", encoding="utf-8")
    (work / "p.kicad_sch").write_text(SCH, encoding="utf-8")
    _call(CP.create_footprint, str(work), "Part2", pads=PADS, datasheet=datasheet)
    b = pcbnew.BOARD()
    for a, z in (((10, 10), (40, 10)), ((40, 10), (40, 30)), ((40, 30), (10, 30)), ((10, 30), (10, 10))):
        s = pcbnew.PCB_SHAPE(b)
        s.SetShape(pcbnew.SHAPE_T_SEGMENT)
        s.SetStart(pcbnew.VECTOR2I_MM(*a))
        s.SetEnd(pcbnew.VECTOR2I_MM(*z))
        s.SetLayer(pcbnew.Edge_Cuts)
        b.Add(s)
    fp = load_footprint("p_lib:Part2", work)
    fp.SetReference("J1")
    fp.SetAttributes(fp.GetAttributes() | pcbnew.FP_BOARD_ONLY)   # "not in schematic": there is no symbol for it
    fp.SetPosition(pcbnew.VECTOR2I_MM(25, 20))
    b.Add(fp)
    pcb = work / "p.kicad_pcb"
    b.Save(str(pcb))
    return pcb


def _pcb_failures(work: Path) -> list[str]:
    others = [s for s in DC._SECTIONS if s != "pcb"]
    return DC.check_board(str(work), intent={}, skip=others)["sections"]["pcb"]["failures"]


def test_a_footprint_with_no_datasheet_stops_the_order_and_the_check(work):
    pcb = _project(work, datasheet="")
    assert F.unsourced_footprints(load(str(pcb)), work) == {"p_lib:Part2": ["J1"]}
    res = _call(F.fab_package, str(pcb))
    assert res["ok"] is False and [b["code"] for b in res["blocked_by"]] == ["unsourced"]
    assert not (work / "fab").exists(), "nothing may be exported while a guessed footprint is on the board"
    assert any("p_lib:Part2 (J1)" in f and "no datasheet" in f for f in _pcb_failures(work))
    assert _call(F.fab_package, str(pcb), waive=["unsourced"])["ok"] is True  # the user's own call


def test_a_tilde_datasheet_counts_as_none(work):
    pcb = _project(work, datasheet="~")
    assert F.unsourced_footprints(load(str(pcb)), work) == {"p_lib:Part2": ["J1"]}


def test_a_package_from_an_older_board_is_flagged(work):
    pcb = _project(work, datasheet="Vendor drawing rev B, page 3")
    assert F.unsourced_footprints(load(str(pcb)), work) == {}
    res = _call(F.fab_package, str(pcb))
    assert res["ok"] is True, res
    man = json.loads((work / "fab" / "jlcpcb" / F.MANIFEST).read_text(encoding="utf-8"))
    assert man["board"] == "p.kicad_pcb" and len(man["board_sha256"]) == 64
    assert F.stale_packages(pcb) == []
    assert not [f for f in _pcb_failures(work) if "fab/" in f or "datasheet" in f]

    b = load(str(pcb))  # the board moves on after the export, as run 1's did
    b.FindFootprintByReference("J1").SetPosition(pcbnew.VECTOR2I_MM(20, 20))
    b.Save(str(pcb))
    assert F.stale_packages(pcb) == ["fab/jlcpcb was made from an older version of the board: run fab_package again"]
    assert "fab/jlcpcb was made from an older version of the board: run fab_package again" in _pcb_failures(work)

    (work / "fab" / "old").mkdir()  # a package from before the record existed
    assert any(m.startswith("fab/old has no record") for m in F.stale_packages(pcb))

    assert _call(F.fab_package, str(pcb))["ok"] is True
    assert [m[:22] for m in F.stale_packages(pcb)] == ["fab/old has no record "]


def test_the_package_says_how_check_board_ended_on_this_design(work):
    """Never run; run on this design; then the board, the schematic or the intent changed. The package is
    written each time. Catches: an order that says nothing about a check_board that failed or never ran, or
    that takes one made on another version as its own."""
    pcb = _project(work, datasheet="drawing")

    def order():
        res = _call(F.fab_package, str(pcb))
        assert res["ok"] is True, res
        man = json.loads((work / "fab" / "jlcpcb" / F.MANIFEST).read_text(encoding="utf-8"))
        assert man["check_board"] == res["check_board"], man
        told = [n for n in res["notes"] if n.startswith("check_board: ")]
        assert bool(told) is (res["check_board"]["passed"] is not True), res["notes"]
        if faults := res["check_board"].get("failures"):    # the faults first, then what was not checked
            why = res["check_board"]["why"]
            assert faults[0] in told[0] and told[0].index(faults[0]) < told[0].index(why), told
        return res["check_board"]

    def check():
        return DC.check_board(str(work), skip=[s for s in DC._SECTIONS if s not in ("erc", "pcb", "voltages")])
    (work / "intent.json").write_text('{"rails": {"+3V3": {"min": 3.2, "max": 3.4}}}', encoding="utf-8")
    never = order()
    assert never["status"] == "not checked" and "has not been run" in never["why"], never
    ended = check()
    assert ended["status"] == "failed", ended     # the schematic has no such rail
    now = order()
    assert (now["status"], now["passed"], now["failures"]) == ("failed", False, ended["failures"]), now

    b = load(str(pcb))
    b.FindFootprintByReference("J1").SetPosition(pcbnew.VECTOR2I_MM(20, 20))
    b.Save(str(pcb))
    old = order()
    assert old["status"] == "not checked" and "another version (it said: failed)" in old["why"], old
    assert "p.kicad_pcb" in old["why"] and "p.kicad_sch" not in old["why"], old
    for name, change in (("p.kicad_sch", lambda: (work / "p.kicad_sch").write_text(SCH + "\n", encoding="utf-8")),
                         ("intent", lambda: (work / "intent.json").write_text('{"ambient_c_max": 50}', encoding="utf-8"))):
        check()
        assert order()["status"] == "failed"
        change()
        old = order()
        assert old["status"] == "not checked" and old["why"].endswith(f"not the same now: {name}"), old


def test_an_edited_sub_sheet_is_another_version(work):
    from kicad_mcp.sch.hierarchy import add_sheet
    from kicad_mcp.design.project import create_project
    p = create_project(str(work / "h"), "h")
    add_sheet(p["schematic"], "child")
    child, = (f for f in Path(p["schematic"]).parent.glob("*.kicad_sch") if f.name != "h.kicad_sch")
    DC.check_board(p["project"], skip=[s for s in DC._SECTIONS if s != "erc"])
    assert "another version" not in DC.last_check(p["board"]).get("why", "")
    child.write_text(child.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert DC.last_check(p["board"])["why"].endswith(f"not the same now: {child.name}")


def test_a_board_reached_by_another_path_is_the_same_board(work):
    """The project folder and a link to it, as Windows' short RUNNER~1 stands for runneradmin. Catches: the schematic's
    files named by one path and the folder by the other, so that every check read as one of another version."""
    import os
    import subprocess
    from kicad_mcp.sch.hierarchy import add_sheet
    from kicad_mcp.design.project import create_project
    p = create_project(str(work / "h"), "h")
    add_sheet(p["schematic"], "child")
    link = work / "deep" / "er" / "link"
    link.parent.mkdir(parents=True)
    if os.name == "nt":     # a junction needs no right to make links
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(work / "h")], check=True, capture_output=True)
    else:
        link.symlink_to(work / "h", target_is_directory=True)
    said = [DC.design_files(d / "h.kicad_sch", d / "h.kicad_pcb") for d in (work / "h", link)]
    assert said[0] == said[1] and set(said[0]) == {"h.kicad_sch", "child.kicad_sch", "h.kicad_pcb"}, said
    DC.check_board(str(link / "h.kicad_pro"), skip=[s for s in DC._SECTIONS if s != "erc"])
    for d in (link, work / "h"):
        assert "another version" not in DC.last_check(str(d / "h.kicad_pcb")).get("why", ""), d


def test_a_sheet_on_another_drive_is_a_file_like_any_other(work, monkeypatch):
    """Windows has no relative path from C: to D:. Catches: check_board and fab_package stopped by it."""
    import os
    from kicad_mcp.sch.hierarchy import add_sheet
    from kicad_mcp.design.project import create_project
    p = create_project(str(work / "h"), "h")
    add_sheet(p["schematic"], "child")
    real = os.path.relpath

    def relpath(f, start=os.curdir):
        if Path(f).name == "child.kicad_sch":
            raise ValueError("path is on mount 'D:', start on mount 'C:'")
        return real(f, start)
    monkeypatch.setattr(os.path, "relpath", relpath)
    out = DC.design_files(Path(p["schematic"]), Path(p["board"]))
    assert set(out) == {"h.kicad_sch", "h.kicad_pcb", (work / "h" / "child.kicad_sch").resolve().as_posix()}, out


def test_the_old_package_being_replaced_is_no_fault_of_the_new_one(work):
    """Order, move a part, check_board, order again. Catches: the new package saying check_board failed, over
    the very package it replaced."""
    pcb = _project(work, datasheet="drawing")
    assert _call(F.fab_package, str(pcb))["ok"] is True
    b = load(str(pcb))
    b.FindFootprintByReference("J1").SetPosition(pcbnew.VECTOR2I_MM(20, 20))
    b.Save(str(pcb))
    out = DC.check_board(str(work), skip=[s for s in DC._SECTIONS if s != "pcb"])
    assert any("fab/jlcpcb was made from an older version" in f for f in out["failures"]), out
    kept = DC.last_check(str(pcb))
    assert not [f for f in kept.get("failures", []) if "fab/" in f], kept
    assert (kept["status"] == "failed") is bool(kept.get("failures")), kept


def test_a_check_with_another_intent_is_not_this_designs(work):
    pcb = _project(work, datasheet="drawing")
    DC.check_board(str(work), intent={"ambient_c_max": 90}, skip=[s for s in DC._SECTIONS if s != "erc"])
    out = DC.last_check(str(pcb))
    assert out["status"] == "not checked" and out["why"].endswith("intent"), out


def test_a_refusal_names_the_old_package_still_on_disk(work):
    """Order, break the board, order again. Catches: 'Nothing was exported' with the old zip beside it,
    unmentioned; the user's files deleted; a package of this same design called old."""
    pcb = _project(work, datasheet="drawing")
    zip_ = Path(_call(F.fab_package, str(pcb))["zip"])
    was = zip_.read_bytes()
    lib = work / "p_lib.pretty" / "Part2.kicad_mod"
    good = lib.read_text(encoding="utf-8")

    lib.unlink()            # refused, and the design itself is the one that was packaged
    res = _call(F.fab_package, str(pcb))
    assert res["ok"] is False and [o["outdated"] for o in res["old_packages"]] == [False], res
    assert zip_.name in res["note"] and not (zip_.parent / F.OLD_NOTE).exists(), res["note"]

    lib.write_text(good, encoding="utf-8")
    b = load(str(pcb))
    for d in list(b.GetDrawings()):
        b.Delete(d)
    b.Save(str(pcb))
    res = _call(F.fab_package, str(pcb))
    assert res["ok"] is False, res
    old, = res["old_packages"]
    assert old["outdated"] is True and "p.kicad_pcb" in old["why"] and zip_.name in old["files"], old
    assert zip_.name in res["note"] and "do not order it" in res["note"], res["note"]
    assert "Do not order" in (zip_.parent / F.OLD_NOTE).read_text(encoding="utf-8")
    assert zip_.read_bytes() == was, "the user's files are theirs to delete"

    man = zip_.parent / F.MANIFEST
    record = json.loads(man.read_text(encoding="utf-8"))
    was_board = pcb.read_bytes()

    def left():
        return _call(F._left_behind, pcb, zip_.parent)
    man.write_text(json.dumps({**record, "board": "q.kicad_pcb"}), encoding="utf-8")    # another board's package
    (zip_.parent / F.OLD_NOTE).unlink()
    old = left()                # q.kicad_pcb isn't here: another project's, or this board under its old name
    assert old[0]["outdated"] is None and "q.kicad_pcb" in old[0]["why"] and not (zip_.parent / F.OLD_NOTE).exists()
    (work / "q.kicad_pcb").write_bytes(b"")
    assert left() == [] and not (zip_.parent / F.OLD_NOTE).exists()
    man.write_text(json.dumps(record), encoding="utf-8")
    assert left()[0]["outdated"] is True and (zip_.parent / F.OLD_NOTE).exists()
    man.write_text(json.dumps({**record, "made_from": {pcb.name: F._sha(pcb), "p.kicad_sch": F._sha(work / "p.kicad_sch")}}),
                   encoding="utf-8")            # the design is again what the package was made from
    assert left()[0]["outdated"] is False and not (zip_.parent / F.OLD_NOTE).exists()
    now = {pcb.name: F._sha(pcb), "p.kicad_sch": F._sha(work / "p.kicad_sch")}
    for was_from, named in (({**now, "gone.kicad_sch": "0"}, "gone.kicad_sch"), ({pcb.name: now[pcb.name]}, "p.kicad_sch")):
        man.write_text(json.dumps({**record, "made_from": was_from}), encoding="utf-8")      # a sheet taken away since, and one added
        assert left()[0]["outdated"] is True and left()[0]["why"].endswith(named), left()
    (zip_.parent / F.OLD_NOTE).unlink()
    man.write_text(json.dumps({"board": pcb.name, "board_sha256": F._sha(pcb)}), encoding="utf-8")   # made before sheets were recorded
    assert left()[0]["outdated"] is None and "schematic" in left()[0]["why"], left()
    assert pcb.read_bytes() == was_board

    man.unlink()                                # no record: named, not judged, nothing written
    res = _call(F.fab_package, str(pcb))
    assert res["old_packages"][0]["outdated"] is None and not (zip_.parent / F.OLD_NOTE).exists(), res


def test_stock_parts_copied_into_the_project_say_where_they_came_from(work):
    from kicad_mcp.sch import sch_project_more as SPM
    pcb = _project(work, datasheet="")
    stock = "Resistor_SMD:R_0603_1608Metric"
    res = _call(SPM.copy_library_footprint, stock, str(work), "p_lib", new_name="R_local")
    text = Path(res["path"]).read_text(encoding="utf-8")
    assert F.datasheet_of(text) == f"copied from {stock}"
    # a copy of the project's own guessed footprint stays guessed
    _call(SPM.copy_library_footprint, "p_lib:Part2", str(work), "p_lib", new_name="Part2_copy")
    assert F.datasheet_of((work / "p_lib.pretty" / "Part2_copy.kicad_mod").read_text(encoding="utf-8")) == ""

    b = load(str(pcb))
    for ref, fpid, x in (("R1", "p_lib:R_local", 15), ("R2", "Part2_copy", 35)):
        fp = load_footprint(fpid if ":" in fpid else f"p_lib:{fpid}", work)
        fp.SetReference(ref)
        fp.SetPosition(pcbnew.VECTOR2I_MM(x, 15))
        b.Add(fp)
    b.Save(str(pcb))
    assert F.unsourced_footprints(load(str(pcb)), work) == {"p_lib:Part2": ["J1"], "p_lib:Part2_copy": ["R2"]}

    (work / "p_lib.pretty" / "Part2_copy.kicad_mod").unlink()
    assert "p_lib:Part2_copy (library file missing)" in F.unsourced_footprints(load(str(pcb)), work)


def test_a_project_table_entry_for_a_stock_library_is_not_a_project_footprint(work):
    from kicad_mcp.app import FOOTPRINT_DIR
    pcb = _project(work, datasheet="")
    table = work / "fp-lib-table"
    table.write_text(table.read_text(encoding="utf-8").replace(
        "\n)", f'\n\t(lib (name "Resistor_SMD") (type "KiCad") (uri "{(FOOTPRINT_DIR / "Resistor_SMD.pretty").as_posix()}") '
        '(options "") (descr ""))\n)'), encoding="utf-8")
    b = load(str(pcb))
    fp = load_footprint("Resistor_SMD:R_0603_1608Metric", work)
    fp.SetReference("R1")
    fp.SetPosition(pcbnew.VECTOR2I_MM(15, 15))
    b.Add(fp)
    b.Save(str(pcb))
    assert F.unsourced_footprints(load(str(pcb)), work) == {"p_lib:Part2": ["J1"]}


def test_an_unreadable_record_counts_as_none(work):
    pcb = _project(work, datasheet="drawing")
    (work / "fab" / "jlcpcb").mkdir(parents=True)
    (work / "fab" / "jlcpcb" / F.MANIFEST).write_text("{not json", encoding="utf-8")
    assert F.stale_packages(pcb) == ["fab/jlcpcb has no record of the board it was made from: run fab_package "
                                     "again, or delete the folder if it is not an order package"]


def test_the_package_of_another_board_is_not_replaced(work):
    """Two boards that share an out_dir: a second one in the folder, and one of the same name in another project. Catches: the first one's order files
    gone without a word. A board that was only renamed still replaces its own, and so does one whose project was moved whole."""
    import shutil
    import pytest
    for d in ("one", "two"):
        (work / d).mkdir()
    one, two, orders = _project(work / "one", "drawing"), _project(work / "two", "drawing"), work / "orders"
    assert F.fab_package(str(one), out_dir=str(orders))["ok"] is True
    was = (orders / "p-JLCPCB.zip").read_bytes()
    with pytest.raises(ValueError, match="order package of another board") as e:
        F.fab_package(str(two), out_dir=str(orders))
    assert str(one.resolve()) in str(e.value) and (orders / "p-JLCPCB.zip").read_bytes() == was
    beside = one.with_name("q.kicad_pcb")
    for ext in (".kicad_pcb", ".kicad_sch", ".kicad_pro"):
        shutil.copy2(one.with_suffix(ext), beside.with_suffix(ext))
    with pytest.raises(ValueError, match="order package of another board"):
        F.fab_package(str(beside), out_dir=str(orders))
    assert F.fab_package(str(one), out_dir=str(orders))["ok"] is True
    for ext in (".kicad_pcb", ".kicad_sch", ".kicad_pro"):      # renamed: p is gone, q is what it was
        one.with_suffix(ext).unlink()
    out = F.fab_package(str(beside), out_dir=str(orders))
    assert out["ok"] is True and any("p.kicad_pcb" in n for n in out["notes"]), out["notes"]
    shutil.copytree(work, moved := work.with_name(work.name + "_moved"))
    try:
        assert F.fab_package(str(moved / "one" / "q.kicad_pcb"), out_dir=str(moved / "orders"))["ok"] is True
    finally:
        shutil.rmtree(moved)


def test_gerbers_made_by_hand_are_not_taken_for_a_packages(work):
    """A folder with no record, its zip named as a package's and gerbers/<board>-*.gbr beside it, as KiCad's own plot names them: this tool writes .gtl
    and the like. Catches: the hand-made files deleted; a record whose "files" holds something else than names stopping the order."""
    pcb, out = _project(work, datasheet="drawing"), work / "fab" / "jlcpcb"
    (out / "gerbers").mkdir(parents=True)
    (out / "p-JLCPCB.zip").write_bytes(b"")
    (out / "gerbers" / "p-F_Cu.gtl").write_text("x", encoding="utf-8")
    assert F._foreign(out) == []
    (out / "gerbers" / "p-F_Cu.gbr").write_text("x", encoding="utf-8")
    assert F._foreign(out) == ["gerbers/p-F_Cu.gbr"]
    (out / "gerbers" / "p-F_Cu.gbr").unlink()
    (out / F.MANIFEST).write_text(json.dumps({"board": "p.kicad_pcb", "files": ["p-JLCPCB.zip", "gerbers/p-F_Cu.gtl", ["x"], None, {}]}), encoding="utf-8")
    assert F._foreign(out) == [] and F.fab_package(str(pcb))["ok"] is True


def test_an_error_excluded_in_kicad_is_accepted_and_told(work):
    """An ERC error that the user excluded in KiCad's own window. Catches: the order and check_board refusing it all the same; it passing unmentioned;
    another error of the same kind let through with it."""
    from kicad_mcp.checks.cli_tools import run_erc
    from kicad_mcp.design.project import create_project
    from kicad_mcp.sch import schematic as SC
    p = create_project(str(work / "x"), "x")
    for i, ref in enumerate(("U1", "U2")):
        SC.add_symbol(p["schematic"], "Regulator_Linear:AMS1117-3.3", 60 + 60 * i, 60, ref=ref, footprint="Package_TO_SOT_SMD:SOT-223-3_TabPin2")
        for n in (1, 2, 3):
            SC.label_pin(p["schematic"], f"{ref}.{n}", f"{ref}_{n}")      # two supply pins each that nothing drives: an error
    fab = lambda: {x["code"]: x["why"] for x in F.fab_package(p["board"], waive=["outline", "empty", "parity"]).get("blocked_by", [])}  # noqa: E731
    errs = [d for d in run_erc(p["schematic"], max_items=None)["details"] if d["severity"] == "error"]
    assert len(errs) == 4 and "erc" in fab()
    rep = json.loads(Path(p["schematic"]).with_suffix(".erc.json").read_text(encoding="utf-8"))
    pro = Path(p["schematic"]).with_suffix(".kicad_pro")
    data = json.loads(pro.read_text(encoding="utf-8"))

    def exclude(n):
        """The first n of them as eeschema writes it: type|x|y|first item|second item|their sheets, and a comment."""
        rows = []
        for s in rep["sheets"]:
            for v in [v for v in s["violations"] if v["severity"] == "error"][:n]:
                pin, = v["items"]
                x, y = (round(pin["pos"][k] * 1e6) for k in "xy")
                rows.append(["|".join([v["type"], str(x), str(y), pin["uuid"], "00000000-0000-0000-0000-000000000000", s["uuid_path"], ""]), ""])
        data.setdefault("erc", {})["erc_exclusions"] = rows
        pro.write_text(json.dumps(data), encoding="utf-8")
    exclude(99)
    shown = run_erc(p["schematic"], max_items=None)
    assert shown["by_severity"].get("excluded") == len(errs), shown
    assert "erc" not in fab()
    told = DC.check_board(p["project"], skip=[s for s in DC._SECTIONS if s != "erc"])["sections"]["erc"]
    assert sum("excluded in KiCad's ERC" in w for w in told["warnings"]) == len(errs) and not [f for f in told["failures"] if not f.startswith("lint")], told
    exclude(1)
    assert "erc" in fab()

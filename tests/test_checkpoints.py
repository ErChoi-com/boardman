"""restore_checkpoint undoes any file edit made after checkpoint (every design file byte for byte,
files added since removed, files deleted since back), a restore is itself undone by its undo_id,
and edit_check(since=) reports exactly the ERC/DRC types an edit made worse.

Why: an undo that misses one file (a sub-sheet, the .kicad_dru, a project library) leaves a
project that matches neither state; a restore that can't be undone loses the work it replaced;
and a delta that reports noise (or nothing) teaches the caller to ignore it.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from quality import properties as P

from kicad_mcp.design import checkpoints as CK

ALLOWED = (ValueError, KeyError, FileNotFoundError, FileExistsError, TypeError, RuntimeError)


def _state(pd: Path) -> dict:
    """Every design file by KiCad's own endings, looked for here and not by the tool's list of what it keeps."""
    kinds = {".kicad_sch", ".kicad_pcb", ".kicad_pro", ".kicad_dru", ".kicad_sym", ".kicad_mod", ".kicad_wks"}
    files = [p for p in pd.rglob("*") if p.is_file() and (p.suffix in kinds or p.name in ("sym-lib-table", "fp-lib-table")) and not {".checkpoints", "backups"} & set(p.relative_to(pd).parts)]
    return {p.relative_to(pd).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


def _edits(project):
    """Edits touching every kind of tracked file, as (name, do) pairs."""
    from kicad_mcp.pcb import board as B, rules
    from kicad_mcp.lib import custom_parts as CP
    from kicad_mcp.sch import hierarchy as H, schematic as SC
    sch, brd, proj = project["schematic"], project["board"], project["project"]
    pd = Path(proj).parent
    return [
        ("symbol", lambda: SC.add_symbol(sch, "Device:R", 76.2, 76.2, footprint="Resistor_SMD:R_0805_2012Metric")),
        ("footprint", lambda: B.place_footprint(brd, "Resistor_SMD:R_0805_2012Metric", "R9", "1k", 110, 110)),
        ("subsheet", lambda: H.add_sheet(sch, "Sub", file="sub.kicad_sch")),
        ("rules", lambda: rules.set_custom_rules(brd, '(rule "X" (condition "A.NetName == \'A\'") (constraint clearance (min 0.3mm)))')),
        ("netclass", lambda: rules.set_net_class(brd, "HV", clearance_mm=0.5)),
        ("library", lambda: CP.create_symbol(proj, "PARTX", [{"number": "1", "name": "A"}])),
        ("footprint_lib", lambda: CP.create_footprint(proj, "FPX", pattern={"kind": "row", "pins": 2, "pitch_mm": 2.54,
                                                                              "pad_mm": [1.7, 1.7], "drill_mm": 1.0})),
        ("delete_dru", lambda: [f.unlink() for f in pd.glob("*.kicad_dru")]),
    ]


def _gen_edits(rng):
    """A random non-empty subset of edits, in random order (later edits build on earlier ones)."""
    k = rng.randint(1, 8)
    return rng.sample(range(8), k)


def test_restore_undoes_edits_and_restore_is_undoable(board, project):
    """Fails if a restore leaves any tracked file different from the checkpoint, keeps a file
    added since, misses a deleted one, or if restoring undo_id doesn't bring the edits back."""
    pd = Path(project["project"]).parent
    edits = _edits(project)

    def check(order):
        CK.checkpoint(str(pd))
        cid = CK.list_checkpoints(str(pd))[-1]["id"]
        before = _state(pd)
        for i in order:
            edits[i][1]()
        edited = _state(pd)
        res = CK.restore_checkpoint(str(pd), cid)
        assert _state(pd) == before, f"restore left differences after edits {[edits[i][0] for i in order]}: " \
            f"{sorted(set(_state(pd).items()) ^ set(before.items()))[:6]}"
        CK.restore_checkpoint(str(pd), res["undo_id"])
        assert _state(pd) == edited, "restoring undo_id did not bring the edited project back"
        CK.restore_checkpoint(str(pd), cid)  # next case starts from the clean project again

    P.for_all(_gen_edits, check, seeds=range(10))


def test_net_classes_are_the_files_whoever_changed_them_last(board, project):
    """Net classes set by the tool, by hand in the project file (as KiCad's own window does) and by restore_checkpoint, in random order, with board edits
    between; the file and what the board sees against a plain dict. Catches: the next board edit writing back the project that KiCad kept in memory, over
    a restored checkpoint (PWR at 1.0 mm became 2.0 again) or over a class changed in KiCad; a net's colour lost the same way."""
    from kicad_mcp.pcb import board as B, pcb_more as M, rules
    pd, pro = Path(project["project"]).parent, Path(project["project"])
    _routed_pair(board)
    net = "A"

    def read():
        d = json.loads(pro.read_text(encoding="utf-8"))["net_settings"]
        return {c["name"]: c["track_width"] for c in d["classes"] if c["name"] in ("PWR", "SIG")}, (d.get("net_colors") or {}).get(net)

    def gen(rng):
        return [(rng.choice(["tool", "hand", "edit", "edit", "colour", "keep", "back"]), rng.choice(["PWR", "SIG"]), rng.randint(2, 30) / 10,
                 f"#{rng.randrange(256 ** 3):06X}") for _ in range(8)]
    clean = CK.checkpoint(str(pd))["id"]

    def run(steps):
        CK.restore_checkpoint(str(pd), clean)
        classes, colour, kept = {}, read()[1], None
        for what, name, width, css in [*steps, ("edit", "", 0, "")]:
            if what == "tool":
                rules.set_net_class(board, name, track_width_mm=width)
                classes[name] = width
            elif what == "hand" and name in classes:
                d = json.loads(pro.read_text(encoding="utf-8"))
                next(c for c in d["net_settings"]["classes"] if c["name"] == name)["track_width"] = width
                pro.write_text(json.dumps(d, indent=2), encoding="utf-8")
                classes[name] = width
            elif what == "edit":
                B.add_text(board, "x", 100, 100)
            elif what == "colour":
                M.set_net_color(board, net, css)
                colour = M._css(css)
            elif what == "keep":
                kept = CK.checkpoint(str(pd))["id"], dict(classes), colour
            elif what == "back" and kept:
                CK.restore_checkpoint(str(pd), kept[0])
                classes, colour = dict(kept[1]), kept[2]
            assert read() == (classes, colour), (what, name, width)
            seen = {n: rules._class_info(c)["track_width_mm"] for n, c in rules._classes(B.load(board)).items() if n in ("PWR", "SIG")}
            assert seen == classes, (what, name, width)
    P.for_all(gen, run, seeds=range(12))


def test_last_is_the_one_taken_last_whatever_the_clock_does(board, project, monkeypatch):
    """The clock stands still (Windows' moves in 16 ms steps), summer time ends, or it is set back.
    Catches: 'last' taken from the sorted ids, so a checkpoint without a label sorted before the
    'before-restore' one of the same tick, and an hour of new ones before the older ones."""
    pd = Path(project["project"]).parent
    monkeypatch.setenv("TZ", "CET-1CEST,M3.5.0,M10.5.0/3")
    if hasattr(CK.time, "tzset"):
        CK.time.tzset()
    t = 1792888200.0          # 2026-10-25 02:30 CEST; 45 minutes later it is 02:15 CET
    for now in (t, t, t + 2700, t + 2700, t + 7200, t - 86400, t - 86400):
        monkeypatch.setattr(CK.time, "time", lambda now=now: now)
        for label in ("before-restore", None, "a"):
            cid = CK.checkpoint(str(pd), label=label)["id"]
            assert CK.list_checkpoints(str(pd))[-1]["id"] == cid == CK._find(pd, "last").name, (now, label)
    ids = [c["id"] for c in CK.list_checkpoints(str(pd))]
    assert len(set(ids)) == len(ids) == 21
    monkeypatch.undo()
    if hasattr(CK.time, "tzset"):
        CK.time.tzset()


def test_checkpoint_with_no_edit_changes_nothing(board, project):
    """compare=True and restore on an unchanged project: nothing changed, nothing removed."""
    pd = Path(project["project"]).parent
    before = _state(pd)
    cid = CK.checkpoint(project["schematic"], label="clean")["id"]
    row = CK.list_checkpoints(project["board"], compare=True)[-1]
    assert row["id"] == cid and row["changed"] == [] and row["added_since"] == [] and row["removed_since"] == [], row
    res = CK.restore_checkpoint(str(pd), "last")
    assert res["changed"] == res["removed"] == res["recreated"] == [], res
    assert _state(pd) == before


def test_damaged_checkpoint_is_refused_untouched(board, project):
    """A checkpoint whose copy was altered must be refused before anything is overwritten."""
    from kicad_mcp.pcb import board as B
    pd = Path(project["project"]).parent
    cid = CK.checkpoint(str(pd))["id"]
    B.place_footprint(project["board"], "Resistor_SMD:R_0805_2012Metric", "R1", "1k", 110, 110)
    edited = _state(pd)
    f = next((pd / CK.DIR / cid / "files").glob("*.kicad_pcb"))
    f.write_text(f.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    try:
        CK.restore_checkpoint(str(pd), cid)
    except RuntimeError as e:
        assert "damaged" in str(e)
    else:
        raise AssertionError("restored from a damaged checkpoint")
    assert _state(pd) == edited, "a refused restore still changed files"


def test_checkpoint_tools_never_crash_on_hostile_ids(board, project):
    pd = str(Path(project["project"]).parent)
    bad = ["", "..", "../..", "last", "20990101-000000-000000", "x" * 300, "a/b", "C:\\Windows", "\0"]

    def gen(rng):
        return rng.choice(bad)

    def f(cid):
        return CK.restore_checkpoint(pd, cid)

    P.never_crashes(f, gen, allowed=ALLOWED, seeds=range(30))
    P.never_crashes(lambda lab: CK.checkpoint(pd, label=lab), gen, allowed=ALLOWED, seeds=range(30))
    assert not any(c["id"].endswith(("..", "b")) for c in CK.list_checkpoints(pd))


# ----------------------------------------------------------------------------- edit_check
def _routed_pair(brd):
    """Two resistors on the board, R1.1-R2.1 on net A, routed: DRC clean apart from R1.2/R2.2."""
    from kicad_mcp.pcb import board as B, routing as R
    B.place_footprint(brd, "Resistor_SMD:R_0805_2012Metric", "R1", "1k", 110, 115)
    B.place_footprint(brd, "Resistor_SMD:R_0805_2012Metric", "R2", "1k", 130, 115)
    R.assign_net(brd, "A", ["R1.1", "R2.1"])
    R.assign_net(brd, "B", ["R1.2", "R2.2"])


def test_edit_check_reports_exactly_what_an_edit_broke(board, project):
    """A track shorting nets A and B must show up as a worse 'shorting_items' (or clearance) type
    and nothing else may get worse; with no edit the delta is empty."""
    from kicad_mcp.pcb import board as B, routing as R
    brd = project["board"]
    _routed_pair(brd)
    cid = CK.checkpoint(brd)["id"]

    same = CK.edit_check(brd, since=cid)
    assert same["changed"] == {} and same["ok"], f"no edit, but a delta: {same['changed']}"

    def check(_):
        r = CK.edit_check(brd, since=cid)
        assert r["ok"], f"edit_check says worse: {r['worse']}"

    def break_it(_):
        pads = {p["pad"]: (p["x_mm"], p["y_mm"]) for p in B.get_pads(brd, "R1")}
        a, b = pads["R1.1"], pads["R1.2"]
        R.add_track(brd, [list(a), list(b)], width_mm=0.25, layer="F.Cu", net="A")

    P.catches(check, lambda rng: None, break_it=break_it, seeds=range(1))
    r = CK.edit_check(brd, since=cid)
    assert set(r["worse"]) & {"shorting_items", "clearance", "tracks_crossing"}, r
    assert r["total_after"] > r["total_before"]
    assert set(r["worse"]) <= {"shorting_items", "clearance", "tracks_crossing", "unconnected_items",
                               "solder_mask_bridge", "copper_edge_clearance"}, r["worse"]


def test_edit_check_sees_a_net_that_was_cut(project):
    """The one track between R1 and R2 taken away. Catches: the unconnected pads left out of the count, so that an edit which cuts a net is ok."""
    from kicad_mcp.pcb import board as B, routing as R
    brd = project["board"]
    _routed_pair(brd)
    at = {p["pad"]: [p["x_mm"], p["y_mm"]] for r in ("R1", "R2") for p in B.get_pads(brd, r)}
    (x0, y0), (x1, y1) = at["R1.1"], at["R2.1"]
    R.add_track(brd, [[x0, y0], [x0, y0 - 5], [x1, y0 - 5], [x1, y1]], width_mm=0.25, layer="F.Cu", net="A")
    cid = CK.checkpoint(brd)["id"]
    assert CK.edit_check(brd, since=cid)["ok"]
    R.delete_tracks(brd, net="A")
    r = CK.edit_check(brd, since=cid)
    assert not r["ok"] and set(r["worse"]) == {"unconnected_items"}, r


def test_edit_check_schematic_delta(project):
    """ERC side: adding an unconnected resistor makes pin_not_connected worse by exactly its two pins."""
    from kicad_mcp.sch import schematic as SC
    sch = project["schematic"]
    SC.add_symbol(sch, "Device:R", 76.2, 76.2, footprint="Resistor_SMD:R_0805_2012Metric")
    cid = CK.checkpoint(sch)["id"]
    SC.add_symbol(sch, "Device:R", 127, 76.2, footprint="Resistor_SMD:R_0805_2012Metric")
    r = CK.edit_check(sch, since=cid, preview=True)
    assert r["changed"].get("pin_not_connected", {}).get("delta") == 2, r["changed"]
    assert r["worse"] == ["pin_not_connected"], r["worse"]
    assert r["preview"] and all(Path(p).exists() for p in r["preview"])


def test_a_missing_path_never_resolves_to_a_parent_project(project):
    """A path that does not exist is refused, even when a folder above it holds a .kicad_pro: it
    is never taken as that parent project (which could be a whole temp or home folder to copy).
    Catches: project_dir climbing from a typo to a stray .kicad_pro high up and checkpointing (or
    rglob-scanning) everything under it; the fuzz found this hanging on checkpoint('top')."""
    pd = Path(project["project"]).parent

    def gen(rng):
        return rng.choice(["top", "nope/deeper", "x.kicad_sch", "sub/missing.kicad_pcb"])

    def check(rel):
        before = list((pd / ".checkpoints").rglob("*")) if (pd / ".checkpoints").exists() else []
        for fn in (CK.project_dir, CK.checkpoint):
            try:
                fn(str(pd / rel))
            except FileNotFoundError:
                continue
            raise AssertionError(f"{fn.__name__}({rel!r}) resolved a missing path to {pd}")
        after = list((pd / ".checkpoints").rglob("*")) if (pd / ".checkpoints").exists() else []
        assert after == before, "a checkpoint was written for a missing path"

    P.for_all(gen, check, seeds=range(8))

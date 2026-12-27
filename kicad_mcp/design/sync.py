"""Headless 'Update PCB from Schematic': netlist -> footprints + pad nets."""
from __future__ import annotations

import tempfile
from pathlib import Path

import pcbnew

from ..kicad import sexpr as S
from ..app import cli, flip, fp_info, get_or_create_net, load, load_footprint, mcp, mm, pt, save


_STD_FIELDS = {"Reference", "Value", "Footprint", "Datasheet", "Description"}


_FLAGS = {"exclude_from_bom": pcbnew.FP_EXCLUDE_FROM_BOM, "exclude_from_pos_files": pcbnew.FP_EXCLUDE_FROM_POS_FILES,
          "dnp": pcbnew.FP_DNP}      # what a part's netlist entry says of it -> the footprint's attribute


def _read_netlist(schematic_path: str):
    from ..sch.hierarchy import project_root
    schematic_path = str(project_root(schematic_path))  # a sub-sheet alone has no complete netlist
    out = Path(tempfile.mkdtemp(prefix="kicad_net_")) / "net.net"
    cli("sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(out), schematic_path)
    tree = S.parse(out.read_text(encoding="utf-8"))
    comps = []
    for c in S.walk(S.first(tree, "components"), "comp"):
        tst = S.first(c, "tstamps")
        sp = S.first(c, "sheetpath")
        comps.append({
            "ref": S.first(c, "ref")[1],
            "value": S.first(c, "value")[1] if S.first(c, "value") else "",
            "datasheet": S.first(c, "datasheet")[1] if S.first(c, "datasheet") else "",
            "description": S.first(c, "description")[1] if S.first(c, "description") else "",
            "flags": {S.first(q, "name")[1] for q in S.find(c, "property") if S.first(q, "name")} & set(_FLAGS),
            "footprint": S.first(c, "footprint")[1] if S.first(c, "footprint") else "",
            "uuid": tst[1] if tst else None,
            "sheet_tstamps": S.first(sp, "tstamps")[1] if sp and S.first(sp, "tstamps") else "/",
            "sheet_names": S.first(sp, "names")[1] if sp and S.first(sp, "names") else "/",
            "sheet_file": next((S.first(q, "value")[1] for q in S.find(c, "property")
                                if S.first(q, "name") and S.first(q, "name")[1] == "Sheetfile"
                                and S.first(q, "value")), ""),
            "fields": {S.first(f, "name")[1]: (f[2] if len(f) > 2 else "") for f in S.walk(S.first(c, "fields") or [], "field")
                       if S.first(f, "name") and S.first(f, "name")[1] not in _STD_FIELDS},
        })
    nets = []
    for n in S.walk(S.first(tree, "nets"), "net"):
        nodes = [(S.first(nd, "ref")[1], S.first(nd, "pin")[1]) for nd in S.find(n, "node")]
        nets.append({"name": S.first(n, "name")[1], "nodes": nodes})
    return comps, nets


@mcp.tool()
def sync_pcb_from_schematic(schematic_path: str, board_path: str | None = None,
                            remove_extra: bool = False, staging_x_mm: float | None = None,
                            staging_y_mm: float | None = None) -> dict:
    """Headless 'Update PCB from Schematic': add footprints for new symbols (placed in a staging grid
    beside the board), update values, fields, 'do not populate' / 'exclude from BOM' / 'exclude from position
    files' and footprints (a changed one keeps its place, side, angle and lock), and assign every pad its net.
    Symbols need a Footprint field (set it with add_symbol(footprint=...) or set_symbol_field).
    remove_extra=True deletes footprints whose symbol no longer exists (mounting holes etc. 'H*'
    and anything locked are kept). Run this again any time the schematic changes."""
    from ..sch.hierarchy import project_root
    board_path = board_path or str(project_root(schematic_path).with_suffix(".kicad_pcb"))
    comps, nets = _read_netlist(schematic_path)
    b = load(board_path)
    proj = Path(board_path).parent
    on_board = {f.GetReference(): f for f in b.GetFootprints()}

    bb = b.GetBoardEdgesBoundingBox()
    if staging_x_mm is None:
        staging_x_mm = (mm(bb.GetRight()) + 10) if bb.GetWidth() else 100.0
    if staging_y_mm is None:
        staging_y_mm = mm(bb.GetY()) if bb.GetWidth() else 100.0

    added, updated, missing_fp, replaced = [], [], [], []
    flagged: dict = {}
    slot = 0
    for c in comps:
        if not c["footprint"]:
            missing_fp.append(c["ref"])
            continue
        fp = on_board.get(c["ref"])
        if fp is not None and fp.GetFPIDAsString() != c["footprint"]:
            # footprint changed in the schematic: swap it, keeping position/rotation/side
            pos, rot, flipped, locked = fp.GetPosition(), fp.GetOrientationDegrees(), fp.IsFlipped(), fp.IsLocked()
            b.Delete(fp)
            fp = load_footprint(c["footprint"], proj)
            b.Add(fp)
            fp.SetPosition(pos)
            if flipped:
                flip(fp)
            fp.SetOrientationDegrees(rot)       # after the flip, which changes the angle
            fp.SetLocked(locked)
            replaced.append(c["ref"])
        elif fp is None:
            fp = load_footprint(c["footprint"], proj)
            b.Add(fp)
            fp.SetPosition(pt(staging_x_mm + (slot % 5) * 6, staging_y_mm + (slot // 5) * 6))
            slot += 1
            added.append(c["ref"])
        fp.SetReference(c["ref"])
        for k in ("Datasheet", "Description"):  # as Update PCB writes them: hidden, on Fab
            v = c[k.lower()]
            if v in ("~",):
                v = ""
            if fp.GetFieldText(k) != v:
                fp.SetField(k, v)
        attrs = want = fp.GetAttributes()
        for flag, bit in _FLAGS.items():
            want = want | bit if flag in c["flags"] else want & ~bit
        pos = pcbnew.FP_EXCLUDE_FROM_POS_FILES
        if attrs & pos and not want & pos:      # a test point's footprint says so itself: that stays
            try:
                want |= load_footprint(c["footprint"], proj).GetAttributes() & pos
            except Exception:  # noqa: BLE001 - its library is gone: nobody to ask, so as the board has it
                want |= pos
        if want != attrs:
            fp.SetAttributes(want)
            if c["ref"] not in added:
                flagged[c["ref"]] = [f if want & bit else f"not {f}" for f, bit in _FLAGS.items() if (want ^ attrs) & bit]
        for k, v in c["fields"].items():  # custom fields (LCSC, MPN, ...) travel to the board
            if v and (not fp.HasField(k) or fp.GetFieldText(k) != v):
                new_field = not fp.HasField(k)
                fp.SetField(k, v)
                if new_field:  # like KiCad's Update PCB: hidden, on Fab, never printed on the silkscreen
                    f = fp.GetField(k) if hasattr(fp, "GetField") else fp.GetFieldByName(k)
                    f.SetVisible(False)
                    f.SetLayer(pcbnew.B_Fab if fp.IsFlipped() else pcbnew.F_Fab)
        if fp.GetValue() != c["value"]:
            fp.SetValue(c["value"])
            if c["ref"] not in added:
                updated.append(c["ref"])
        if c["uuid"]:
            try:
                sheet = c["sheet_tstamps"].rstrip("/")
                fp.SetPath(pcbnew.KIID_PATH(f"{sheet}/{c['uuid']}"))
            except Exception:  # noqa: BLE001 - linking is best effort
                pass
        # which sheet the part is on, as KiCad's Update PCB writes it (group by sheet, cross-probing)
        fp.SetSheetname(c["sheet_names"])
        if c["sheet_file"]:
            fp.SetSheetfile(c["sheet_file"])
        on_board[c["ref"]] = fp

    # nets
    pad_net = {}
    for n in nets:
        for ref, pin in n["nodes"]:
            pad_net[(ref, pin)] = n["name"]
    net_objs = {name: get_or_create_net(b, name) for name in {n["name"] for n in nets}}
    assigned = 0
    for ref, fp in on_board.items():
        for pad in fp.Pads():
            name = pad_net.get((ref, pad.GetNumber()))
            if name:
                pad.SetNet(net_objs[name])
                assigned += 1
            elif ref in {c["ref"] for c in comps}:
                pad.SetNetCode(0)

    removed = []
    if remove_extra:
        sch_refs = {c["ref"] for c in comps}
        for ref, fp in list(on_board.items()):
            if ref not in sch_refs and not ref.startswith("H") and not fp.IsLocked():
                b.Delete(fp)
                removed.append(ref)

    save(b, board_path)
    return {"board": board_path, "added": added, "replaced_footprint": replaced, "value_updated": updated,
            **({"flags_changed": flagged} if flagged else {}),
            "removed": removed, "symbols_without_footprint": missing_fp,
            "nets": len(nets), "pads_assigned": assigned,
            "note": "New footprints are in a staging grid to the right of the board; move them into place."}


@mcp.tool()
def get_netlist(schematic_path: str) -> dict:
    """The schematic's connectivity: components (ref, value, footprint) and nets with their pins."""
    comps, nets = _read_netlist(schematic_path)
    return {"components": [{k: c[k] for k in ("ref", "value", "footprint")} for c in comps],
            "nets": [{"name": n["name"], "pins": [f"{r}.{p}" for r, p in n["nodes"]]} for n in nets]}

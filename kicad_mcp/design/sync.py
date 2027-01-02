"""Headless 'Update PCB from Schematic': netlist -> footprints + pad nets."""
from __future__ import annotations

from collections import Counter
from pathlib import Path

import pcbnew

from ..app import flip, load, load_footprint, mcp, mm, pt, save
from ..pcb.part import spare_pads
from ..sch import netlist as NL

_FLAGS = {"exclude_from_bom": pcbnew.FP_EXCLUDE_FROM_BOM, "exclude_from_pos_files": pcbnew.FP_EXCLUDE_FROM_POS_FILES,
          "dnp": pcbnew.FP_DNP}      # what a part's netlist entry says of it -> the footprint's attribute

_APART = ("old_tracks_join: nets that tracks drawn before now short, with pads at their ends. The schematic has parted them, or a replaced "
          "footprint numbers its pads otherwise: take those tracks up, or put the old footprint back in the schematic.")
_NO_PAD = "pins_without_pad: the footprint has no pad of that number, so the pin is joined to nothing: another footprint, or other pin numbers."
_NO_PIN = ("pads_without_pin: the symbol has no pin of that number, so the pad is joined to nothing. A chip's pad for heat wants a pin to ground; on an LED, a "
           "diode or a transistor in such a case, hold the symbol's pin numbers against the datasheet's: the part's legs may be numbered otherwise.")


def _joined_by_tracks(b) -> list:
    """(the board's tracks and vias that are one piece of copper, the pads they join), for each piece."""
    b.BuildConnectivity()
    near = b.GetConnectivity()
    out, seen = [], set()
    for t in b.GetTracks():
        if t.m_Uuid.AsString() in seen:
            continue
        pads, mine, todo = {}, [], [t]
        while todo:
            x = todo.pop()
            if x.m_Uuid.AsString() in seen:
                continue
            seen.add(x.m_Uuid.AsString())
            mine.append(x)
            pads.update({(p.GetParentFootprint().GetReference(), p.GetNumber()): p for p in near.GetConnectedPads(x)})
            todo += [i for i in near.GetConnectedItems(x) if isinstance(i, pcbnew.PCB_TRACK)]
        out.append((mine, list(pads.values())))
    return out


@mcp.tool()
def sync_pcb_from_schematic(schematic_path: str, board_path: str | None = None,
                            remove_extra: bool = False, staging_x_mm: float | None = None,
                            staging_y_mm: float | None = None) -> dict:
    """Headless 'Update PCB from Schematic': add footprints for new symbols (in a staging grid
    beside the board), update values, fields, 'do not populate' / 'exclude from BOM' / 'exclude from position
    files' and footprints (a changed one keeps its place, side, angle and lock), and assign every pad its net.
    Symbols need a Footprint field (set it with add_symbol(footprint=...) or set_symbol_field).
    remove_extra=True deletes footprints whose symbol is gone (not mounting holes, 'H*', nor
    anything locked). Run it again after the schematic changes;
    it names old tracks that now short."""
    from ..sch.hierarchy import project_root
    board_path = board_path or str(project_root(schematic_path).with_suffix(".kicad_pcb"))
    comps, nets = NL.read(schematic_path)
    if open_ := sorted({c["ref"] for c in comps if c["ref"].endswith("?")}):
        raise ValueError(f"parts with no number yet ({', '.join(open_)}): all that share such a name would be one part on the board. Number them first "
                         "with tidy(annotate={...}); nothing was written")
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
    not_found: dict = {}        # a part whose footprint is in no library here doesn't stop the others, as in KiCad's own window

    def drawn(ref: str, name: str):
        try:
            return load_footprint(name, proj)
        except (ValueError, FileNotFoundError, KeyError, OSError) as e:
            not_found[ref] = f"{name}: {str(e).rstrip('.')}."
    slot = 0
    for c in comps:
        if not c["footprint"]:
            missing_fp.append(c["ref"])
            continue
        fp = on_board.get(c["ref"])
        if fp is not None and fp.GetFPIDAsString() != c["footprint"]:
            # footprint changed in the schematic: swap it, keeping position/rotation/side
            pos, rot, flipped, locked = fp.GetPosition(), fp.GetOrientationDegrees(), fp.IsFlipped(), fp.IsLocked()
            if new := drawn(c["ref"], c["footprint"]):      # else the one that is there stays
                b.Delete(fp)
                fp = new
                b.Add(fp)
                fp.SetPosition(pos)
                if flipped:
                    flip(fp)
                fp.SetOrientationDegrees(rot)       # after the flip, which changes the angle
                fp.SetLocked(locked)
                replaced.append(c["ref"])
        elif fp is None:
            if (fp := drawn(c["ref"], c["footprint"])) is None:
                continue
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
    joined = _joined_by_tracks(b) if len(b.GetTracks()) else []
    pad_net, pins = {}, {}
    for n in nets:
        pins.update(n["pins"])
        for ref, pin in n["nodes"]:
            pad_net[(ref, pin)] = n["name"]
    net_objs = {}
    for name in sorted({n["name"] for n in nets}):      # by its exact name: /OUT of the root sheet is not the OUT of a global label
        if not (net := b.FindNet(name)):
            b.Add(net := pcbnew.NETINFO_ITEM(b, name))
        net_objs[name] = net
    assigned = 0
    went: dict = {}         # old net -> {new net: how many pads went there}
    for ref, fp in on_board.items():
        for pad in fp.Pads():
            name = pad_net.get((ref, pad.GetNumber()))
            if name:
                if (old := pad.GetNetname()) and old not in net_objs:
                    went.setdefault(old, Counter())[name] += 1
                pad.SetNet(net_objs[name])
                name_, type_ = pins[ref, pad.GetNumber()]   # as Update PCB writes them; auto_place tells supply pins by them
                pad.SetPinFunction(name_)
                pad.SetPinType(type_)
                assigned += 1
            elif ref in {c["ref"] for c in comps}:
                pad.SetNetCode(0)

    # a net that has another name now takes its pours, its loose vias and the pads of parts of the board alone along, as KiCad's own update does
    renamed = {old: new.most_common(1)[0][0] for old, new in went.items()}
    moved_on = [x for x in [*b.Zones(), *b.GetPads(), *(t for tracks, pads in joined for t in tracks if not pads)] if x.GetNetname() in renamed]
    for x in moved_on:
        x.SetNet(net_objs[renamed[x.GetNetname()]])

    no_pad: dict = {}       # a pin of the symbol that the footprint has no pad for is joined to nothing on the board
    for ref, pin in sorted(pad_net):
        if ref in on_board and ref not in not_found and not on_board[ref].FindPadByNumber(pin):
            no_pad.setdefault(ref, []).append(pin)
    drawn_pins: dict = {}
    for ref, pin in pad_net:
        drawn_pins.setdefault(ref, set()).add(pin)
    no_pin = {ref: spare for ref, pins_ in sorted(drawn_pins.items()) if ref in on_board and ref not in not_found
              and (spare := spare_pads([p.GetNumber() for p in on_board[ref].Pads() if p.IsOnCopperLayer()], pins_))}

    removed = []
    if remove_extra:
        sch_refs = {c["ref"] for c in comps}
        for ref, fp in list(on_board.items()):
            if ref not in sch_refs and not ref.startswith("H") and not fp.IsLocked():
                b.Delete(fp)
                removed.append(ref)

    apart = []      # what the old tracks now short
    for tracks, pads in joined:
        by: dict = {}
        for p in pads:
            if p.GetNetname():
                by.setdefault(p.GetNetname(), []).append(f"{p.GetParentFootprint().GetReference()}.{p.GetNumber()}")
                net = p.GetNet()
        if len(by) == 1:        # the copper goes along with its pads (KiCad does so itself on saving, but not for every track)
            for t in tracks:
                t.SetNet(net)
        elif by:
            apart.append({n: sorted(ps)[:3] for n, ps in sorted(by.items())})

    save(b, board_path)
    return {"board": board_path, "added": added, "replaced_footprint": replaced, "value_updated": updated,
            **({"flags_changed": flagged} if flagged else {}),
            "removed": removed, "symbols_without_footprint": missing_fp,
            **({"footprint_not_found": {r: f"{w}{' The one on the board stays.' if r in on_board else ' It is not on the board.'}"
                                        for r, w in not_found.items()}} if not_found else {}),
            **({"pins_without_pad": no_pad} if no_pad else {}),
            **({"pads_without_pin": no_pin} if no_pin else {}),
            **({"old_tracks_join": apart} if apart else {}),
            "nets": len(nets), "pads_assigned": assigned,
            "note": " ".join(["New footprints are in a staging grid to the right of the board; move them into place.",
                              *([_APART] if apart else []), *([_NO_PAD] if no_pad else []), *([_NO_PIN] if no_pin else [])])}


@mcp.tool()
def get_netlist(schematic_path: str) -> dict:
    """The schematic's connectivity: components (ref, value, footprint) and nets with their pins."""
    comps, nets = NL.read(schematic_path)
    return {"components": [{k: c[k] for k in ("ref", "value", "footprint")} for c in comps],
            "nets": [{"name": n["name"], "pins": [f"{r}.{p}" for r, p in n["nodes"]]} for n in nets]}

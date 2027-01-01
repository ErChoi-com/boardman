"""Draw an existing schematic's sheets again, every part and connection as it was: only the drawing changes.

What is joined to what is read off each sheet as it stands, the layout draws it afresh, and KiCad's own netlist of the
whole design must come out the same or every file is put back.
"""
from __future__ import annotations

import re
from pathlib import Path

from ..app import check_not_open, mcp
from ..kicad.files import read_text, write_bytes
from ..kicad.own_names import called_otherwise


def _plain(name: str) -> str:
    """A net's name with the slashes that KiCad writes as {slash}."""
    return name.replace("{slash}", "/")


def read_sheet(path: str, netlist: list | None = None) -> dict:
    """A sheet's connections as drawn: {"nets" {name: pins}, "power" {rail: pins}, "nc" pins, "ports" {name that goes to
    other sheets: [global or hierarchical, shape]}, "flags" pins whose net carries a PWR_FLAG, "named" [nets whose name is
    drawn], "rail_symbols" {rail: library id of its symbol}, "ways_out" [[net, another label of it to other sheets, global or hierarchical, shape]], "labels_out" the texts of its labels to other sheets, "parts" how many}. netlist: the design's nets by KiCad's own reading (get_netlist), so that what is joined is
    what KiCad joins, however the wires and names lie on one another; read when not given."""
    from ..sch import hierarchy as H, schematic as SC
    from ..sch import sch_drawing_check as D
    from ..kicad import sexpr as S
    from .sync import get_netlist
    if netlist is None:
        root = H.project_root(path)
        netlist = get_netlist(str(root) if Path(root).exists() else path)["nets"]
    s = SC.Sch(path)
    here, rails, flagged = {}, {}, []
    marks = {D._k(m[1], m[2]) for nc in S.find(s.tree, "no_connect") for m in [S.first(nc, "at")]}
    segs, labels = D._wires_and_labels(s.tree)
    pins, parts, _, full = D._connectivity(s, segs, labels)
    for ref, pin, pt, value, _, _ in pins:
        if value is None:
            here[pin] = pt
        elif not value.upper().endswith("PWR_FLAG"):
            rails[_plain(value)] = value
    for ref, pin, _, value, _, _ in pins:
        if value and value.upper().endswith("PWR_FLAG"):
            root = full.find(("P", pin))
            near = sorted(q for r, q, _, v, _, _ in pins if v is None and full.find(("P", q)) == root)
            flagged += near[:1]
    shape = {str(lb[1]): [h.removesuffix("_label"), str((S.first(lb, "shape") or ["", "bidirectional"])[1])]
             for h in ("global_label", "hierarchical_label") for lb in S.find(s.tree, h)}
    known = {_plain(text): text for _, text, _, _ in labels}
    signs = {}
    for _, _, t in s.placed():
        if SC._is_power(s, t) and ":" in SC._lib_key(t):
            signs.setdefault(str(SC._prop(t, "Value")), SC._lib_key(t))
    out = {"nets": {}, "power": {}, "nc": [], "ports": {}, "flags": [], "named": [], "rail_symbols": signs, "ways_out": [], "labels_out": sorted(shape),
           "parts": sum(1 for r in parts if not r.startswith("#"))}
    for n in netlist:
        ps = sorted(q for q in n["pins"] if q in here)
        if not ps:
            continue
        name = _plain(n["name"].rsplit("/", 1)[-1])
        name = rails.get(name, known.get(name, name))
        on = {full.find(("P", q)) for q in ps}
        said = lambda t: any(full.find(("N", kind, t)) in on for kind in ("power", "global", "local"))
        if (name in rails.values() or name in known.values()) and not said(name):       # a name of another sheet, here of another net
            name = next((t for t in sorted({*rails.values(), *known.values()}) if said(t)), "")
        out_by = [t for t in sorted(shape) if full.find(("N", "global", t)) in on]
        if out_by and name not in shape and name not in rails.values():        # KiCad names a net by the sheet above; here it goes by its way out
            name = out_by[0]
        out["ways_out"] += [[name, t, *shape[t]] for t in out_by if t != name]
        if len(n["pins"]) == 1 and here[ps[0]] in marks:
            out["nc"].append(ps[0])
        elif name in rails.values():
            out["power"].setdefault(name, []).extend(ps)
        elif name in known.values():
            out["nets"][name] = ps
            out["named"].append(name)
            if name in shape:
                out["ports"][name] = shape[name]
        elif len(ps) > 1:           # KiCad named it after a pin: nobody gave it a name, and it keeps none
            out["nets"][f"N_{ps[0].replace('.', '_')}"] = ps
        for q in flagged:
            if q in ps:
                out["flags"].append(q)
    return out


def redraw_sheet(spec: dict) -> dict:
    """One sheet drawn again (spec: {"path", "was"?: read_sheet of it}); its paper and what the layout says of it."""
    from ..sch import schematic as SC
    from ..sch.sch_autoplace import WIRING, strip
    from .netlist_design import draw_sheet
    path = spec["path"]
    was = spec.get("was") or read_sheet(path)
    s = SC.Sch(path)
    s.text, _ = strip(s.text, (*WIRING, "bus", "bus_entry"))     # (what a bus joined is drawn net by net)
    s.save()
    return draw_sheet({**was, "path": path})


def _joined(root) -> dict:
    """The design's nets by KiCad's own reading: {pins: name}, the name None where KiCad made it up from a pin."""
    from .sync import get_netlist
    return {tuple(sorted(n["pins"])): None if n["name"].startswith(("Net-(", "unconnected-(")) else n["name"]
            for n in get_netlist(str(root))["nets"]}


@mcp.tool()
def redraw_schematic(schematic_path: str, sheets: list[str] | None = None) -> dict:
    """Draw a design's sheets again from what is already on them: every part, value, footprint and connection stays, and
    parts, wires, labels and power symbols are laid out afresh in the project's style (set_schematic_style). For a
    schematic whose drawing is untidy, or after its style changed; the board stays linked to it.
    sheets: the names of the sheet files to redraw ("mcu" or "mcu.kicad_sch"; default all). Notes and graphics stay where
    they are. KiCad's netlist is compared before and after, and every file is put back when a connection changed.
    Returns the drawing check's faults on each sheet before and after; drawn_longer: chips drawn with more room between
    their pins; left_alone: sheets that stay as they were, and why; renamed: nets that KiCad calls by another of their labels now;
    now_named: nets that had no name and got one where a wire no longer joins them (sync_pcb_from_schematic
    carries it to the board)."""
    import os
    import tempfile
    from ..kicad import sexpr as S
    from ..kicad.workers import run_all
    from ..sch import hierarchy as H, sch_drawing_check as D
    from ..sch.sch_router import _NAME_OK
    from .sync import get_netlist
    root = H.project_root(schematic_path)
    files = list(dict.fromkeys(str(n["file"]) for n in H.tree(root) if Path(n["file"]).exists()))
    if sheets is not None:
        if not isinstance(sheets, list) or not sheets or not all(isinstance(x, str) for x in sheets):
            raise ValueError("sheets must be a list of sheet names like ['mcu'], or left out for all")
        stems = {Path(f).stem: f for f in files}
        lost = [x for x in sheets if Path(x).name.removesuffix(".kicad_sch") not in stems]
        if lost:
            raise ValueError(f"no such sheet: {', '.join(lost)}; the design has {', '.join(sorted(stems))}")
        files = [stems[Path(x).name.removesuffix(".kicad_sch")] for x in sheets]
    for f in files:
        check_not_open(f)
    before = {f: Path(f).read_bytes() for f in files}
    netlist = get_netlist(str(root))["nets"]
    work = {f: read_sheet(f, netlist) for f in files}
    drawn = [f for f in files if work[f]["parts"]]
    left = {}       # sheets that can't be drawn so
    for f in drawn:
        if any(S.find(box, "pin") for box in S.find(S.parse(read_text(f)), "sheet")):
            left[f] = "it has boxes of other sheets with pins on them, and what goes to such a box is not drawn here; tidy(grid=...) and move(schematic_symbol=...) are"
        elif any(not _NAME_OK.fullmatch(t) or re.search(r"\[\d+\.\.\d+\]$", t) for t in work[f]["labels_out"]):
            left[f] = "a bus goes from it to other sheets, and here every net is drawn by itself"
        elif len(H.instance_paths(Path(f))[1]) > 1:
            left[f] = "it is placed more than once in the design, and each copy's connections can't be held"
        elif called_otherwise(f, read_text(f), root):
            left[f] = "it lies outside the project's folder, and some of its parts have another name in this design than the one written on them"
    if left and (sheets is not None or len(left) == len(drawn)):
        raise ValueError("; ".join(f"{Path(f).name}: {why}" for f, why in left.items()))
    drawn = [f for f in drawn if f not in left]
    faults = {f: len(D._sheet(Path(f))) for f in drawn}
    nets = _joined(root)
    try:
        specs = [{"worker": "kicad_mcp.design.redraw:redraw_sheet", "name": str(i), "path": f, "was": work[f]} for i, f in enumerate(drawn)]
        specs.sort(key=lambda s: -work[s["path"]]["parts"])
        with tempfile.TemporaryDirectory(prefix="boardman-redraw-") as tmp:
            got = run_all(specs, os.cpu_count() or 2, Path(tmp))
        bad = [f"{Path(s['path']).name}: {g['error']}" for s, g in zip(specs, got) if "error" in g]
        if bad:
            raise ValueError("; ".join(bad))
        now = _joined(root)
        # of a net's several labels on sheets KiCad takes the one it comes to first, and that can be another one now
        swapped = {n: now[p] for p, n in nets.items() if n and now.get(p) and now[p] != n and n[0] == now[p][0] == "/"}
        odd = [p for p in now if p not in nets][:3] + [p for p in nets if p not in now][:3] + [
            f"{n} is now {now[p]}" for p, n in nets.items() if n is not None and now.get(p, n) != n and n not in swapped][:3]
        if odd:
            raise ValueError(f"the redrawn sheets join pins differently: {odd}")
    except BaseException:
        for f, data in before.items():
            write_bytes(f, data)
        raise
    from ..sch.sch_autoplace import keep_longer
    longer = keep_longer(str(root))
    return {"sheets": {Path(f).stem: {"parts": work[f]["parts"], "faults_before": faults[f], "faults_after": len(D._sheet(Path(f)))}
                       for f in drawn}, "netlist": "same as before", **({"left_alone": {Path(f).stem: why for f, why in left.items()}} if left else {}), **({"drawn_longer": longer} if longer else {}), **({"renamed": swapped} if swapped else {}), **({"now_named": sorted(new)} if (new := [
                now[p] for p, n in nets.items() if n is None and now[p] is not None]) else {})}

"""One-step order package for a fab (JLCPCB by default): checks, Gerbers + drill zipped, BOM and
placement (CPL) CSVs in the fab's upload format.

Profile values (Protel-extension Gerbers without X2, BOM/CPL columns, pads-centre positions, the
EasyEDA-native exemption) and the rotation table data/jlc_rotations.json come from
claynicholson/copper-kicad-mcp (review/fab.py, data/fabs/jlcpcb.json, data/jlc_rotations.json, MIT);
the table itself is the community cpl_rotations_db (matthewlai/JLCKicadTools).
"""
from __future__ import annotations

import csv
import json
import math
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

import pcbnew

from .app import cli, load, mcp, mm

DATA = Path(__file__).with_name("data")
_NATIVE_LIB = re.compile(r"^(?:copper-lcsc|easyeda2kicad|easyeda|lcsc|jlcpcb|jlc[-_ ]?\w*|lceda)$", re.I)
_PART_FIELDS = ("LCSC", "LCSC Part", "LCSC Part #", "LCSC#", "JLCPCB Part", "JLC Part")
_ROT_FIELDS = ("JLC Rotation Offset", "JLCPCB Rotation Offset", "JLC_ROT", "JLC Rotation")
_POS_FIELDS = ("JLC Position Offset", "JLCPCB Position Offset", "JLC_POS")

PROFILES = {
    "jlcpcb": {"bom": ["Comment", "Designator", "Footprint", "LCSC Part #"],
               "cpl": ["Designator", "Mid X", "Mid Y", "Layer", "Rotation"],
               "layers": {"top": "Top", "bottom": "Bottom"}, "rotations": True,
               "notes": ["Upload the zip at jlcpcb.com/quote, enable PCB Assembly, upload the BOM and CPL, and check "
                         "every part's orientation in JLC's placement preview before paying."]},
    "generic": {"bom": ["Comment", "Designator", "Footprint", "Part Number"],
                "cpl": ["Designator", "Mid X", "Mid Y", "Layer", "Rotation"],
                "layers": {"top": "top", "bottom": "bottom"}, "rotations": False, "notes": []},
}


def _rules(project_dir: Path) -> list[dict]:
    rules = []
    for f in (project_dir / "jlc_rotations.json", DATA / "jlc_rotations.json"):
        if f.exists():
            for r in json.loads(f.read_text(encoding="utf-8")).get("rules", []):
                rules.append({**r, "_re": re.compile(r["pattern"])})
    return rules


def _field(fp, names) -> str:
    fields = {f.GetName().lower(): f.GetText() for f in fp.GetFields()}
    for n in names:
        v = fields.get(n.lower(), "").strip()
        if v and v != "~":
            return v
    return ""


def _num(s):
    try:
        return float(str(s).strip())
    except ValueError:
        return None


def _pads_center(fp):
    pads = [p for p in fp.Pads() if p.GetAttribute() != pcbnew.PAD_ATTRIB_NPTH]
    if not pads:
        pos = fp.GetPosition()
        return mm(pos.x), mm(pos.y)
    xs = [p.GetPosition().x for p in pads]
    ys = [p.GetPosition().y for p in pads]
    return mm((min(xs) + max(xs)) / 2), mm((min(ys) + max(ys)) / 2)


def _placement(fp, rules, profile) -> dict:
    """KiCad -> CPL row: pads centre, Y up, bottom side mirrored, fab rotation correction."""
    name = fp.GetFPID().GetLibItemName().wx_str()
    lib = fp.GetFPID().GetLibNickname().wx_str()
    bottom = fp.IsFlipped()
    rot = fp.GetOrientationDegrees()
    base = (180.0 - rot) % 360 if bottom else rot % 360
    corr, off, source = 0.0, (0.0, 0.0), None
    ov = _num(_field(fp, _ROT_FIELDS))
    if ov is not None:
        corr, source = ov, "field"
    elif profile["rotations"] and not _NATIVE_LIB.match(lib):
        for r in rules:
            if r["_re"].search(name):
                corr, source = float(r.get("rotation", 0)), f"rule {r['pattern']}"
                o = r.get("offset") or [0, 0]
                off = (float(o[0]), float(o[1]))
                break
    pov = _field(fp, _POS_FIELDS)
    if pov:
        nums = [x for x in (_num(v) for v in re.split(r"[,;\s]+", pov)) if x is not None]
        if len(nums) >= 2:
            off = (nums[0], nums[1])
    x, y = _pads_center(fp)
    if off != (0.0, 0.0):
        a = math.radians(base)
        ox = off[0] * math.cos(a) + off[1] * math.sin(a)
        oy = -off[0] * math.sin(a) + off[1] * math.cos(a)
        x, y = x + (-ox if bottom else ox), y + oy
    return {"ref": fp.GetReference(), "x": round(x, 4), "y": round(-y, 4), "rotation": round((base + corr) % 360, 2),
            "layer": profile["layers"]["bottom" if bottom else "top"], "correction": corr, "source": source}


def _assembled(fp) -> bool:
    attrs = fp.GetAttributes()
    if attrs & pcbnew.FP_EXCLUDE_FROM_BOM or attrs & pcbnew.FP_BOARD_ONLY or fp.IsDNP():
        return False
    return not fp.GetReference().startswith(("#", "H", "MH", "FID", "TP")) or bool(_field(fp, _PART_FIELDS))


def _gate(board_path: str, waive: set) -> tuple[list[dict], dict]:
    from .cli_tools import run_drc, run_erc
    blockers, facts = [], {}
    b = load(board_path)
    bb = b.GetBoardEdgesBoundingBox()
    facts["size_mm"] = [mm(bb.GetWidth()), mm(bb.GetHeight())]
    facts["layers"] = b.GetCopperLayerCount()
    facts["footprints"] = len(b.GetFootprints())
    if bb.GetWidth() <= 0:
        blockers.append({"code": "outline", "why": "no Edge.Cuts outline", "fix": "set_board_outline"})
    if not b.GetFootprints():
        blockers.append({"code": "empty", "why": "no footprints", "fix": "sync_pcb_from_schematic"})
    sch = Path(board_path).with_suffix(".kicad_sch")
    if sch.exists() and "erc" not in waive:
        erc = run_erc(str(sch), max_items=5)
        errs = [d for d in erc["details"] if d["severity"] == "error"]
        facts["erc"] = {"violations": erc["violations"], "errors": len(errs)}
        if errs:
            blockers.append({"code": "erc", "why": f"{len(errs)} ERC error(s): {[d['description'] for d in errs[:3]]}",
                             "fix": "fix the schematic, or waive=['erc']"})
    if "drc" not in waive or "unrouted" not in waive:
        drc = run_drc(board_path, max_items=8, refill_zones=False)
        errs = [d for d in drc["details"] if d.get("severity") == "error"]
        facts["drc"] = {"violations": drc["violations"], "errors": len(errs), "unconnected": drc["unconnected"]}
        if errs and "drc" not in waive:
            kinds = sorted({d["type"] for d in errs})
            blockers.append({"code": "drc", "why": f"DRC errors: {kinds}", "fix": "fix them, or waive=['drc']"})
        if drc["unconnected"] and "unrouted" not in waive:
            blockers.append({"code": "unrouted", "why": f"{drc['unconnected']} unrouted connection(s)",
                             "fix": "route_board, or waive=['unrouted']"})
    return blockers, facts


@mcp.tool()
def fab_package(board_path: str, fab: str = "jlcpcb", assembly: bool = True, waive: list[str] | None = None,
                out_dir: str | None = None) -> dict:
    """Build the order package for a fab in one call: runs ERC + DRC first and refuses on ERC errors,
    DRC errors, unrouted connections, a missing outline or an empty board (each with the fix), then
    writes <project>/fab/<fab>/: Gerbers + drill files zipped, and with assembly=True a BOM CSV and a
    placement (CPL) CSV in the fab's upload format.
    fab: 'jlcpcb' (Protel Gerbers, 'Comment,Designator,Footprint,LCSC Part #' BOM, JLC CPL with the
    community rotation-correction table; EasyEDA/LCSC-library footprints are left unrotated) or 'generic'.
    Part numbers come from an 'LCSC' field on the symbol/footprint (set_symbol_field(ref,'LCSC','C25804')).
    Per-part fixes: 'JLC Rotation Offset' (degrees) / 'JLC Position Offset' ('x,y' mm) fields, or a
    jlc_rotations.json in the project folder. waive: 'erc','drc','unrouted','outline','empty' or 'all'
    -- only for problems the user knowingly accepts."""
    if fab not in PROFILES:
        raise ValueError(f"fab must be one of {list(PROFILES)}")
    prof = PROFILES[fab]
    w = set(waive or [])
    if "all" in w:
        w = {"erc", "drc", "unrouted", "outline", "empty"}
    blockers, facts = _gate(board_path, w)
    blockers = [x for x in blockers if x["code"] not in w]
    if blockers:
        return {"ok": False, "blocked_by": blockers, "board": facts,
                "note": "Nothing was exported. Fix these or pass waive=[codes] for what you accept."}

    pcb = Path(board_path)
    out = Path(out_dir) if out_dir else pcb.parent / "fab" / fab
    if out.exists():
        shutil.rmtree(out)
    gdir = out / "gerbers"
    gdir.mkdir(parents=True)
    b = load(board_path)
    copper = [b.GetLayerName(l) for l in b.GetEnabledLayers().CuStack()]
    layers = copper + ["F.Paste", "B.Paste", "F.SilkS", "B.SilkS", "F.Mask", "B.Mask", "Edge.Cuts"]
    cli("pcb", "export", "gerbers", "-o", str(gdir), "-l", ",".join(layers), "--no-x2", "--no-netlist",
        "--subtract-soldermask", "--precision", "6", str(pcb))
    cli("pcb", "export", "drill", "-o", str(gdir) + "/", "--format", "excellon", "--excellon-units", "mm",
        "--excellon-zeros-format", "decimal", "--excellon-oval-format", "alternate", "--drill-origin", "absolute",
        "--excellon-separate-th", str(pcb))
    files = sorted(p for p in gdir.iterdir() if p.is_file())
    zpath = out / f"{pcb.stem}-{fab.upper()}.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(f, f.name)
    res = {"ok": True, "dir": str(out), "zip": str(zpath), "gerber_files": [f.name for f in files], "board": facts,
           "waived": sorted(w), "notes": list(prof["notes"])}
    missing_layers = [l for l in ("Edge_Cuts", "F_Cu") if not any(l in f.name for f in files)]
    if missing_layers or not any(f.suffix.lower() in (".drl", ".xln") for f in files):
        res["warning"] = f"check the Gerber set: missing {missing_layers or 'drill file'}"

    if assembly:
        rules = _rules(pcb.parent)
        groups = bom_lines(b)
        no_part = sorted((r for (_, _, part), refs in groups.items() if not part for r in refs), key=_natkey)
        rows, corrected = [], []
        for fp in sorted(b.GetFootprints(), key=lambda f: f.GetReference()):
            if not _assembled(fp):
                continue
            row = _placement(fp, rules, prof)
            rows.append(row)
            if row["source"]:
                corrected.append({"ref": row["ref"], "by": row["correction"], "from": row["source"]})
        bom = out / f"{pcb.stem}-BOM-{fab.upper()}.csv"
        with bom.open("w", newline="", encoding="utf-8") as f:
            wr = csv.writer(f)
            wr.writerow(prof["bom"])
            for (val, fpname, part), refs in groups.items():
                wr.writerow([val, ",".join(refs), fpname, part])
        cpl = out / f"{pcb.stem}-CPL-{fab.upper()}.csv"
        with cpl.open("w", newline="", encoding="utf-8") as f:
            wr = csv.writer(f)
            wr.writerow(prof["cpl"])
            for r in rows:
                wr.writerow([r["ref"], f"{r['x']:.4f}", f"{r['y']:.4f}", r["layer"], f"{r['rotation']:g}"])
        res.update({"bom": str(bom), "cpl": str(cpl), "bom_lines": len(groups), "placed_parts": len(rows),
                    "rotation_corrections": corrected[:40]})
        if no_part:
            res["parts_without_part_number"] = no_part
            res["notes"].append(f"{len(no_part)} part(s) have no LCSC number; the fab will ask you to pick "
                                "them. Add one with set_symbol_field(ref, 'LCSC', 'C...') and re-sync.")
        tht = [fp.GetReference() for fp in b.GetFootprints() if _assembled(fp) and fp.GetAttributes() & pcbnew.FP_THROUGH_HOLE]
        if tht:
            res["notes"].append(f"Through-hole parts {tht[:8]} are hand-soldered at extra cost by most assembly services.")
    if facts["size_mm"][0] > 100 or facts["size_mm"][1] > 100:
        res["notes"].append("Board is larger than 100x100 mm: outside JLCPCB's cheapest price tier.")
    return res


def bom_lines(b) -> dict[tuple, list[str]]:
    """The assembled parts of a loaded board grouped into BOM lines: {(value, footprint, part number):
    [refs]}, refs in natural order, lines ordered by their first ref."""
    groups: dict[tuple, list] = {}
    for fp in b.GetFootprints():
        if _assembled(fp):
            key = (fp.GetValue(), fp.GetFPID().GetLibItemName().wx_str(), _field(fp, _PART_FIELDS))
            groups.setdefault(key, []).append(fp.GetReference())
    for refs in groups.values():
        refs.sort(key=_natkey)
    return dict(sorted(groups.items(), key=lambda kv: _natkey(kv[1][0])))


def _natkey(ref: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", ref)]

"""One-step order package for a fab (JLCPCB by default): checks, Gerbers + drill zipped, BOM and
placement (CPL) CSVs in the fab's upload format.

Profile values (Protel-extension Gerbers without X2, BOM/CPL columns, pads-centre positions, the
EasyEDA-native exemption) and the rotation table data/jlc_rotations.json come from
claynicholson/copper-kicad-mcp (review/fab.py, data/fabs/jlcpcb.json, data/jlc_rotations.json, MIT);
the table itself is the community cpl_rotations_db (matthewlai/JLCKicadTools).
"""
from __future__ import annotations

import contextlib
import csv
import hashlib
import json
import math
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

import pcbnew

from ..answer import first
from ..app import FOOTPRINT_DIR, cli, forget, iu, load, load_footprint, mcp, mm, save
from ..pcb.fabs import fab as fab_entry, fabs, order
from ..checks.verdict import unchecked, verdict
from ..kicad.files import read_text
from ..kicad.cli import meanwhile
from ..kicad.paths import lib_table

DATA = Path(__file__).parents[1] / "data"
_NATIVE_LIB = re.compile(r"^(?:copper-lcsc|easyeda2kicad|easyeda|lcsc|jlcpcb|jlc[-_ ]?\w*|lceda)$", re.I)
_PART_FIELDS = ("LCSC", "LCSC Part", "LCSC Part #", "LCSC#", "JLCPCB Part", "JLC Part")
_ROT_FIELDS = ("JLC Rotation Offset", "JLCPCB Rotation Offset", "JLC_ROT", "JLC Rotation")
_POS_FIELDS = ("JLC Position Offset", "JLCPCB Position Offset", "JLC_POS")

MANIFEST = "fab-manifest.json"  # which board a package was made from
PLACEMENT_NOTE = "PLACEMENT.txt"  # how each part was turned, to compare with the fab's preview
FILL_NOISE_MM = 0.01              # copper areas closer than this to a fresh fill are the same: rounding
_OS_FILE = re.compile(r"\.DS_Store|\._.*|Thumbs\.db|desktop\.ini|\.directory", re.I)     # what a file manager leaves in a folder it showed
OLD_NOTE = "OUT-OF-DATE.txt"     # put into a package that a refused fab_package left behind


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def stale_packages(pcb: Path) -> list[str]:
    """Packages under <project>/fab/ that were not made from the board file as it is now."""
    out, now = [], None
    for d in sorted(p for p in (pcb.parent / "fab").glob("*") if p.is_dir()):
        try:
            made_from = json.loads((d / MANIFEST).read_text(encoding="utf-8")).get("board_sha256")
        except (OSError, ValueError, AttributeError):
            out.append(f"fab/{d.name} has no record of the board it was made from: run fab_package again, "
                       "or delete the folder if it is not an order package")
            continue
        now = now or _sha(pcb)
        if made_from != now:
            out.append(f"fab/{d.name} was made from an older version of the board: run fab_package again")
    return out


def _place(pcb: Path, out: Path) -> str:
    """The board's file as seen from a package's folder: it tells a board from one of the same name in another project, wherever both are moved together."""
    try:
        return Path(os.path.relpath(pcb.resolve(), out.resolve())).as_posix()
    except ValueError:          # another drive of Windows
        return pcb.resolve().as_posix()


def _others(pcb: Path, out: Path) -> str | None:
    """The board file that the package in out was made from when that is another board than pcb and still there; None when a new package may replace it.
    One whose board is gone (renamed, or the project was moved without its packages) was most likely this board's."""
    try:
        made = json.loads((out / MANIFEST).read_text(encoding="utf-8"))
        other = out / made["board_at"] if "board_at" in made else pcb.parent / made["board"]
    except (OSError, ValueError, TypeError, KeyError):
        return None
    return str(other.resolve()) if other.is_file() and not (pcb.exists() and other.samefile(pcb)) else None


def _foreign(out: Path) -> list[str]:
    """What stands in out that no fab_package put there, so out may only be replaced when this is empty. A package names
    its files in its manifest. One from before that is known by its names: <board>-<FAB>.zip, its two csv files, and in
    gerbers only <board>-*.<a Gerber, drill or job file>, with the endings a package's have (.gtl, .gbs ...): a .gbr is someone else's."""
    if out.is_symlink() or out.exists() and not out.is_dir():
        return [out.name]
    if not out.exists():
        return []
    there = {p.relative_to(out).as_posix(): p for p in sorted(out.rglob("*")) if not _OS_FILE.fullmatch(p.name)}
    try:
        made = json.loads((out / MANIFEST).read_text(encoding="utf-8"))
        made = made if isinstance(made, dict) else {}
    except (OSError, ValueError):
        made = {}
    known = "|".join(re.escape(f.upper()) for f in {*fabs(out.parent), *([str(made["fab"])] if made.get("fab") else [])})
    if isinstance(made.get("files"), list):
        ours = {*(f for f in made["files"] if isinstance(f, str)), MANIFEST, OLD_NOTE}.__contains__
    else:
        zips = [m.group(1) for n in there if (m := re.fullmatch(rf"([^/]+)-(?:{known})\.zip", n))]
        stem = re.escape(Path(str(made["board"])).stem if made.get("board") else zips[0] if zips else "")
        ours = re.compile(rf"{re.escape(MANIFEST)}|{re.escape(OLD_NOTE)}|{re.escape(PLACEMENT_NOTE)}|{stem}-(?:{known})\.zip|"
                          rf"{stem}-(?:BOM|CPL)-(?:{known})\.csv|gerbers/{stem}-[^/]+\.(?:g(?!br\b)[a-z0-9]{{1,3}}|gbrjob|drl)", re.I).fullmatch if stem else \
            {}.get
    return [n for n, p in there.items() if p.is_symlink() or not (n == "gerbers" if p.is_dir() else ours(n))]


def _left_behind(pcb: Path, out: Path) -> list[dict]:
    """The packages already on disk when an order is refused: {dir, files, outdated, why}. Nothing is deleted;
    one made from another version of the design gets a note beside its files."""
    from ..checks.design_check import design_files
    try:
        now = design_files(pcb.with_suffix(".kicad_sch"), pcb)
    except Exception:  # noqa: BLE001 - a schematic that can't be read is part of what is refused
        now = {pcb.name: _sha(pcb)}
    found = []
    for d in sorted({*(p for p in (pcb.parent / "fab").glob("*") if p.is_dir()), *([out] if out.is_dir() else [])}):
        try:
            made = json.loads((d / MANIFEST).read_text(encoding="utf-8"))
            other = str(made.get("board", pcb.name))
            if other != pcb.name:       # another board's, or this one's under an old name: never marked as not to be ordered
                if not (pcb.parent / other).exists():
                    found.append({"dir": str(d), "files": sorted(p.name for p in d.iterdir() if p.suffix.lower() in (".zip", ".csv")),
                                  "outdated": None, "why": f"made from {other}, which is not in this board's folder"})
                continue
            was = made.get("made_from") or {pcb.name: made["board_sha256"]}
        except (OSError, ValueError, AttributeError, KeyError):
            made = was = None
        files = sorted(p.name for p in d.iterdir() if p.is_file() and p.suffix.lower() in (".zip", ".csv"))
        if was is None and not files:
            continue
        if was is None:
            why = "no record of the design it was made from"
        elif changed := sorted(f for f in {*was, *(now if "made_from" in made else ())} if was.get(f) != now.get(f)):
            why = f"made from an older version of the design; not the same now: {', '.join(changed)}"
            try:
                (d / OLD_NOTE).write_text(f"Do not order these files. They were {why}.\nfab_package was then asked again and "
                                          "refused; its answer says why. A new package replaces this folder.\n", encoding="utf-8")
            except OSError:
                pass
        else:
            with contextlib.suppress(OSError):          # the design is again the one it was made from
                (d / OLD_NOTE).unlink(missing_ok=True)
            why = ("made earlier from this same design" if "made_from" in made else
                   "made earlier from this same board file; which schematic it was is not on record")
            if made.get("accepted"):
                why += f", with these problems accepted: {', '.join(a['code'] for a in made['accepted'])}"
        outdated = None if was is None or not changed and "made_from" not in made else bool(changed)
        found.append({"dir": str(d), "files": files, "outdated": outdated, "why": why})
    return found


def datasheet_of(kicad_mod: str) -> str:
    """The Datasheet a footprint file names, '' for none or '~'."""
    m = re.search(r'\(property\s+"Datasheet"\s+"([^"]*)"', kicad_mod)
    return m.group(1).strip() if m and m.group(1).strip() != "~" else ""


NO_FILE = " (library file missing)"


def unsourced_footprints(board, project_dir: Path) -> dict[str, list[str]]:
    """Footprints from the project's own libraries whose library file names no datasheet -> refs."""
    stock = FOOTPRINT_DIR.resolve()
    libs = {k: v for k, v in lib_table(project_dir / "fp-lib-table", project_dir).items()
            if not v.resolve().is_relative_to(stock)}  # a table entry pointing at KiCad's own libraries
    bad: dict[str, list[str]] = {}
    for fp in board.GetFootprints():
        lib, name = str(fp.GetFPID().GetLibNickname()), str(fp.GetFPID().GetLibItemName())
        if lib not in libs:
            continue
        f = libs[lib] / f"{name}.kicad_mod"
        if not f.exists():
            bad.setdefault(f"{lib}:{name}{NO_FILE}", []).append(fp.GetReference())
        elif not datasheet_of(read_text(f)):
            bad.setdefault(f"{lib}:{name}", []).append(fp.GetReference())
    return {k: sorted(v, key=_natkey) for k, v in sorted(bad.items())}


def unsourced_say(name: str, refs: list[str]) -> str:
    """One of unsourced_footprints, with what settles it for a footprint that is right as for one that is not."""
    who = f"{name.removesuffix(NO_FILE)} ({', '.join(refs)})"
    if name.endswith(NO_FILE):
        return (f"{who}: the project's library has no such footprint, so which drawing its pads were made from can't be seen. Put its "
                "file back, or make it again from the part's drawing with create_footprint(..., datasheet=...)")
    return (f"{who} is a project footprint with no datasheet, so nothing says its pads were made from the part's drawing. Hold it against "
            "that drawing: if it is right, name the datasheet in its Datasheet property, if not, redraw it with "
            "create_footprint(..., datasheet=..., overwrite=True)")


def _rules(project_dir: Path) -> list[dict]:
    rules = []
    for f in (project_dir / "jlc_rotations.json", DATA / "jlc_rotations.json"):
        if f.exists():
            for r in json.loads(f.read_text(encoding="utf-8")).get("rules", []):
                rules.append({**r, "_re": re.compile(r["pattern"])})
    return rules


def _field(fp, names) -> str:
    return _pick({f.GetName(): f.GetText() for f in fp.GetFields()}, names)


def _pick(fields: dict, names) -> str:
    """The first of names with something in it, upper or lower case alike."""
    fields = {k.lower(): str(v) for k, v in fields.items()}
    for n in names:
        v = fields.get(n.lower(), "").strip()
        if v and v != "~":
            return v
    return ""


def _is_panel(b) -> bool:
    """Whether a loaded board is a panel, made by panelize or KiKit: every net is one of a copy's, Board_<n>-<net>."""
    nets = [n for n in map(str, b.GetNetsByName()) if n]
    return bool(nets) and all(re.match(r"Board_\d+-", n) for n in nets)


def _order_fields_differ(b, sch: Path) -> list[str]:
    """Parts whose part number, or rotation or position correction, is not the same in the schematic and on
    the board. These fields go into the order files, so they are compared whatever severity the project gives
    KiCad's own field comparison. A text variable is left to KiCad."""
    from ..sch.netlist import parts_and_nets
    parts, _ = parts_and_nets(str(sch))
    out = []
    for fp in b.GetFootprints():
        drawn = parts.get(fp.GetReference())
        if drawn is None:       # a part on one side alone is another difference
            continue
        for what, names in (("part number", _PART_FIELDS), ("rotation offset", _ROT_FIELDS), ("position offset", _POS_FIELDS)):
            want, got = _pick(drawn["fields"], names), _field(fp, names)
            if want != got and "${" not in want + got:
                out.append(f"{fp.GetReference()} {what}: {want or 'none'} in the schematic, {got or 'none'} on the board")
    return sorted(out, key=_natkey)


_BOTH_LOOSE = re.compile(r"\((unconnected-.*)\) doesn't match net given by schematic \((unconnected-.*)\)")


def _no_part(fp) -> bool:
    """Whether a footprint is a drawing, a hole or a mark and nothing that gets fitted: by what the board says of it (on the board alone, in
    neither the BOM nor the position file), by a name such as H3 or FID1, or by having at most one number on its pads and none soldered flat."""
    at, out = fp.GetAttributes(), pcbnew.FP_EXCLUDE_FROM_BOM | pcbnew.FP_EXCLUDE_FROM_POS_FILES
    pads = [p for p in fp.Pads() if p.GetNumber()]
    return bool(at & pcbnew.FP_BOARD_ONLY) or at & out == out or re.fullmatch(r"(?:H|MH|FID|LOGO|G)\d+", fp.GetReference()) is not None or (
        len({p.GetNumber() for p in pads}) < 2 and not any(p.GetAttribute() == pcbnew.PAD_ATTRIB_SMD for p in pads))


def differences(drc: dict, b, sch: Path) -> tuple[list[str], list[str]]:
    """(what makes the board another product than the one drawn, what only reads differently) of run_drc's comparison with the schematic. KiCad
    lists them alike. A board drawn by someone else has nearly always some of the second: a datasheet's address or a description that
    changed, the name KiCad makes up for a pin that is on no net, a logo or a hole that no schematic has."""
    from ..checks.cli_tools import PARITY_KINDS
    wired = {fp.GetReference() for fp in b.GetFootprints() if any(p.GetNetname() for p in fp.Pads()) or not _no_part(fp)}
    real, told = [], []
    for d in drc.get("parity_details", ()):
        if d["type"] not in PARITY_KINDS:
            continue
        said = d["description"] + (f" [{d['items'][0]}]" if d["items"] else "")
        loose = d["type"] in ("extra_footprint", "duplicate_footprints") and d["items"] and all(
            i.startswith("Footprint ") and i[len("Footprint "):] not in wired for i in d["items"])
        (told if d["type"] == "footprint_symbol_field_mismatch" or loose or _BOTH_LOOSE.search(d["description"]) else real).append(said)
    if drc["schematic_parity"] is not None:
        real += _order_fields_differ(b, sch)        # of the fields, those that go into the order, whatever the project lets KiCad say
    return real, told


def _num(s):
    try:
        return float(str(s).strip())
    except ValueError:
        return None


def _on_board(fp, dx: float, dy: float) -> tuple[float, float]:
    """A distance as the footprint is drawn in its library (x right, y down) -> the same on the board."""
    a = math.radians(fp.GetOrientationDegrees())
    if fp.IsFlipped():
        dy = -dy
    return dx * math.cos(a) + dy * math.sin(a), dy * math.cos(a) - dx * math.sin(a)


def _faces(fp, dx: float, dy: float) -> str:
    """Which edge of the board a direction of the part points to, as KiCad shows the board (seen from the top)."""
    x, y = _on_board(fp, dx, dy)
    names = ("right", "top right", "top", "top left", "left", "bottom left", "bottom", "bottom right")
    return names[round(math.degrees(math.atan2(-y, x)) / 45) % 8]


def _pads_center(fp):
    """The middle of the box around the part's copper pads, taken with the part turned straight, so that it is the
    same point of the part at any angle. Not the middle of the pads' centres: on a SOT-89 that is 1.6 mm away."""
    pos = fp.GetPosition()
    flat = pcbnew.FOOTPRINT(fp)
    flat.SetOrientationDegrees(0)
    boxes = [p.GetBoundingBox() for p in flat.Pads() if p.IsOnCopperLayer() and p.GetAttribute() != pcbnew.PAD_ATTRIB_NPTH]
    if not boxes:
        return mm(pos.x), mm(pos.y)
    x = (min(b.GetLeft() for b in boxes) + max(b.GetRight() for b in boxes)) / 2 - pos.x
    y = (min(b.GetTop() for b in boxes) + max(b.GetBottom() for b in boxes)) / 2 - pos.y
    a = math.radians(fp.GetOrientationDegrees())
    return mm(pos.x + x * math.cos(a) + y * math.sin(a)), mm(pos.y + y * math.cos(a) - x * math.sin(a))


def _numbers(text: str, unit: str) -> list[float] | None:
    """The numbers of a placement field, their unit written or not; None when something else is in it."""
    nums = [_num(v) for v in re.split(r"[,;\s]+", re.sub(rf"(?<=[\d.])\s*(?:{unit})(?![A-Za-z])", "", text).strip())]
    return None if None in nums or not all(map(math.isfinite, nums)) else nums


def _placement(fp, rules, profile) -> dict:
    """KiCad -> CPL row: pads centre, Y up, bottom side mirrored, fab rotation correction."""
    name = fp.GetFPID().GetLibItemName().wx_str()
    lib = fp.GetFPID().GetLibNickname().wx_str()
    bottom = fp.IsFlipped()
    rot = fp.GetOrientationDegrees()
    base = (180.0 - rot) % 360 if bottom else rot % 360
    corr, off, source, check = 0.0, (0.0, 0.0), None, []
    turn, moved = _field(fp, _ROT_FIELDS), _field(fp, _POS_FIELDS)
    ov, pov = _numbers(turn, "°|deg") if turn else None, _numbers(moved, "mm") if moved else None
    if turn and (ov is None or len(ov) != 1):
        check, ov = [f"angle: its field says {turn!r}, which is not one number of degrees: not used"], None
    if moved and (pov is None or len(pov) != 2):
        check, pov = [*check, f"position: its field says {moved!r}, which is not two numbers in mm: not used"], None
    rule = next((r for r in rules if r["_re"].search(name)), None) if profile["rotations"] and not _NATIVE_LIB.match(lib) else None
    if rule and rule.get("check") and not (ov if rule["check"].startswith("angle") else pov):
        opens = f". Its opening must face the {_faces(fp, *rule['opening'])} of the board, seen from the top" if rule.get("opening") else ""
        check.append(rule["check"] + opens)
    if ov:
        corr, source = ov[0], "field"
    elif rule:
        corr, source = float(rule.get("rotation", 0)), f"rule {rule['pattern']}"
    if pov or rule:         # each field stands in for its own half of the rule
        off = tuple(pov or [float(v) for v in rule.get("offset") or (0, 0)])
    x, y = _pads_center(fp)
    ox, oy = _on_board(fp, *off)
    return {"ref": fp.GetReference(), "x": round(x + ox, 4), "y": round(-y - oy, 4), "rotation": round((base + corr) % 360, 2),
            "layer": profile["sides"]["bottom" if bottom else "top"], "correction": corr, "source": source,
            "kicad_rotation": round(rot % 360, 2), "footprint": name, "offset": off, "check": "; ".join(check) or None}


def _placement_sheet(rows: list[dict], left_out: list[dict], fab: str) -> str:
    """PLACEMENT_NOTE's text: what a person compares with the fab's preview."""
    out = [f"How each part is placed in the {fab} placement file. Compare the parts that were turned with the fab's preview.",
           "Position: the middle of the part's pads, in mm, Y up. KiCad: the angle on the board. File: the angle in the placement",
           "file (on the bottom side 180 minus KiCad's angle, seen from below), with the turn added for this fab.", ""]
    table = [("part", "side", "x", "y", "KiCad", "file", "turned by", "why")]
    def plain(r):
        return not (r["correction"] or r["offset"] != (0.0, 0.0) or r["check"])
    for r in sorted(rows, key=lambda r: (plain(r), _natkey(r["ref"]))):
        why = [{None: "", "field": "the part's own rotation field"}.get(r["source"], f"{r['source']} (fab's own zero angle)")
               if r["correction"] else ""]
        if r["offset"] != (0.0, 0.0):
            why.append(f"moved {r['offset'][0]:g}, {r['offset'][1]:g} mm from the middle of its pads (its field or the project's rule)")
        if r["check"]:
            why.append(f"CHECK IN THE FAB'S PREVIEW: {r['check']}")
        table.append((r["ref"], r["layer"], f"{r['x']:.3f}", f"{r['y']:.3f}", f"{r['kicad_rotation']:g}", f"{r['rotation']:g}",
                      f"{r['correction']:+g}" if r["correction"] else "", "; ".join(w for w in why if w)))
    wide = [max(len(t[i]) for t in table) for i in range(7)]
    out += ["  ".join([*(c.ljust(n) for c, n in zip(t, wide)), t[7]]).rstrip() for t in table]
    if left_out:
        out += ["", "Not placed:", *(f"{', '.join(x['refs'])}: {x['why']}" for x in left_out)]
    return "\n".join(out) + "\n"


# KiCad's names for footprints that are only copper or a hole (a test loop or a Keystone test point is a part)
_BARE_FOOTPRINT = re.compile(r"MountingHole|Fiducial|SolderJumper|TestPoint_(?:(?:THT)?Pad|2Pads|Plated_Hole)", re.I)
_BARE_PADS = frozenset({pcbnew.PAD_PROP_FIDUCIAL_GLBL, pcbnew.PAD_PROP_FIDUCIAL_LOCAL, pcbnew.PAD_PROP_TESTPOINT})


def _bare(fp) -> bool:
    """A feature of the board itself (mounting hole, fiducial, test pad, solder jumper): nothing to buy or place.
    Told by the footprint, never by the reference: HL1 is an LED, H2 can be a header."""
    pads = list(fp.Pads())
    return bool(_BARE_FOOTPRINT.match(fp.GetFPID().GetLibItemName().wx_str())
                or pads and all(p.GetProperty() in _BARE_PADS for p in pads))


def _not_bought(fp) -> str | None:
    """Why a footprint is in neither the BOM nor the placement file, None when it is in the BOM."""
    attrs = fp.GetAttributes()
    if fp.IsDNP():
        return "marked 'do not populate'"
    if attrs & pcbnew.FP_EXCLUDE_FROM_BOM:
        return "marked 'exclude from bill of materials'"
    if attrs & pcbnew.FP_BOARD_ONLY:
        return "on the board only, not in the schematic"
    if _bare(fp) and not _field(fp, _PART_FIELDS):
        return "copper or a hole only (mounting hole, fiducial, test pad or solder jumper)"
    return None


def _assembled(fp) -> bool:
    return _not_bought(fp) is None


def _not_placed(fp) -> str | None:
    """Why a footprint is not in the placement file, None when it is."""
    if why := _not_bought(fp):
        return why
    return ("marked 'exclude from position files': in the BOM, not placed by the machine: solder it by hand or take it off the BOM"
            if fp.GetAttributes() & pcbnew.FP_EXCLUDE_FROM_POS_FILES else None)


def _left_out(b) -> list[dict]:
    """[{why, refs}] of the footprints that are not in the placement file."""
    by: dict[str, list[str]] = {}
    for fp in b.GetFootprints():
        if why := _not_placed(fp):
            by.setdefault(why, []).append(fp.GetReference())
    return [{"why": why, "refs": sorted(refs, key=_natkey)} for why, refs in sorted(by.items())]


def changed_by_hand(b, sch: Path, project_dir: Path) -> list[str]:
    """What was changed on the board alone of the parts that get fitted, and alters what the fab makes or places: a pad smaller than its footprint's in the
    library, one whose mask or paste opening is gone, a part taken out of the placement file. Each can be meant so, and none shows in the files
    at a glance. A footprint that is in no library here has nothing to be held against."""
    from ..sch import netlist as NL
    placed = {c["ref"] for c in NL.read(str(sch))[0] if "exclude_from_pos_files" not in c["flags"]} if sch.exists() else set()
    sides = ((pcbnew.F_Mask, pcbnew.B_Mask, "solder mask opening"), (pcbnew.F_Paste, pcbnew.B_Paste, "solder paste"))

    def facts(fp):
        """[(number, place in the footprint, size, {opening: on how many sides})] of the pads."""
        return [(p.GetNumber(), p.GetFPRelativePosition(), (p.GetSizeX(), p.GetSizeY()), {w: p.IsOnLayer(f) + p.IsOnLayer(k) for f, k, w in sides})
                for p in fp.Pads() if p.IsOnCopperLayer()]
    out = []
    for fp in b.GetFootprints():
        if not _assembled(fp):
            continue
        ref = fp.GetReference()
        try:
            drawn = load_footprint(f"{fp.GetFPID().GetLibNickname()}:{fp.GetFPID().GetLibItemName()}", project_dir)
        except (ValueError, FileNotFoundError, KeyError, OSError):
            drawn = None
        if ref in placed and fp.IsExcludedFromPosFiles() and not (drawn and drawn.IsExcludedFromPosFiles()):
            out.append(f"{ref} is excluded from the placement file on the board alone; the schematic has it placed")
        if drawn is None:
            continue
        mine = pcbnew.FOOTPRINT(fp)
        if mine.IsFlipped():
            mine.Flip(mine.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
        mine.SetOrientationDegrees(0)
        library, gone, small = facts(drawn), {}, []
        for number, at, size, has in facts(mine):
            same = [x for x in library if x[0] == number]
            if not same:
                continue
            _, _, whole, had = min(same, key=lambda x: (x[1] - at).SquaredEuclideanNorm())
            for what in (w for w in has if has[w] < had[w]):
                gone.setdefault(what, []).append(number or "without a number")
            if min(a - w for a, w in zip(sorted(size), sorted(whole))) < -iu(0.001):
                small.append(f"{number or 'without a number'} ({mm(size[0]):g} x {mm(size[1]):g} mm, {mm(whole[0]):g} x {mm(whole[1]):g} in the library)")
        out += [f"{ref} has no {what} on pad{'s' * (len(pads) > 1)} {', '.join(dict.fromkeys(pads))}, where its library footprint has one" for what, pads in gone.items()]
        if small:
            out.append(f"{ref} has smaller pads than its library footprint: {', '.join(small[:3])}{f' and {len(small) - 3} more' if len(small) > 3 else ''}")
    return sorted(out, key=_natkey)


def _filled(board) -> dict:
    """{(net, layer name): what the zones fill there, joined}. By net and layer, not by zone: old boards give every zone
    the same UUID, and a teardrop gets a new one each time the board is loaded."""
    out: dict = {}
    for z in board.Zones():
        if not z.GetIsRuleArea():
            for layer in z.GetLayerSet().Seq():
                out.setdefault((z.GetNetname(), board.GetLayerName(layer)), pcbnew.SHAPE_POLY_SET()).Append(z.GetFilledPolysList(layer))
    for area in out.values():
        area.Simplify()
    return out


def _outdated_zones(board_path: str) -> list[str]:
    """Filled areas whose saved fill is not what filling them now gives. The Gerbers hold the saved fill."""
    from ..pcb.routing import _fill
    saved = _filled(load(board_path))
    if not saved:
        return []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        copy = Path(td) / Path(board_path).name
        for ext in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):      # the project's clearances and rules decide the fill
            if (src := Path(board_path).with_suffix(ext)).exists():
                shutil.copy2(src, copy.with_suffix(ext))
        _fill(str(copy))
        now = _filled(load(str(copy)))
        forget(str(copy))
    out = []
    for net, layer in sorted({*saved, *now}):
        a, c = (pcbnew.SHAPE_POLY_SET(x.get((net, layer)) or pcbnew.SHAPE_POLY_SET()) for x in (saved, now))
        a.BooleanXor(c)
        a.Deflate(iu(FILL_NOISE_MM), pcbnew.CORNER_STRATEGY_CHAMFER_ALL_CORNERS, iu(0.005))
        if a.OutlineCount():
            at = a.Outline(0).BBox().Centre()
            out.append(f"{net or 'no net'} on {layer} (near {mm(at.x):g}, {mm(at.y):g})")
    return out


# KiCad DRC checks that test what a fab can make (spacing, widths, holes, edge); a custom rule on
# anything else (thermal spokes, zone connection) is a design choice, not a fab limit.
FAB_LIMIT_CHECKS = frozenset({"clearance", "hole_clearance", "hole_to_hole", "copper_edge_clearance", "track_width",
                              "annular_width", "via_diameter", "drill_out_of_range"})


# a plated hole a part's lead goes through; a thermal via drawn as a pad is marked so (below_fab_limits)
_PART_HOLE = "{0}.Type == 'Pad' && {0}.Pad_Type == 'Through-hole' && {0}.Fabrication_Property != 'Heatsink pad'"
_LIMIT_RULES = {    # data/fabs.json limit -> (KiCad constraint, condition, layers): the last that fits counts
    "min_clearance_mm": ("clearance", "", ""),      # besides the board minimum: in place of the net classes' own, often wider
    "part_ring_mm": ("annular_width", _PART_HOLE.format("A"), ""),
    "part_hole_to_hole_mm": ("hole_to_hole", f"{_PART_HOLE.format('A')} && {_PART_HOLE.format('B')}", ""),
    "part_hole_to_track_mm": ("hole_clearance", f"{_PART_HOLE.format('A')} && (B.Type == 'Track' || B.Type == 'Arc')", ""),
    "part_hole_to_inner_mm": ("hole_clearance", _PART_HOLE.format("A"), "(layer inner)"),
    "smd_pad_gap_mm": ("clearance", " && ".join(f"{x}.Type == 'Pad' && ({x}.Pad_Type == 'SMD' || {x}.Pad_Type == 'Edge connector')" for x in "AB"), ""),
}


def _slack(key: str, limit: float) -> float:
    """The limit a rule gets: 0.0005 mm under a ring's, the tolerance KiCad gives gaps but not rings. Rounding makes
    0.179999 or 0.179988 of a ring of 0.18."""
    return round(limit - 0.0005, 6) if key == "part_ring_mm" else limit


def _is_via(pad) -> bool:
    """Whether a plated pad is a via drawn as a pad: its hole is 0.3 mm at most (the thinnest lead in KiCad's own library
    has 0.35), or 0.5 at most and marked as a thermal one or inside a surface-mount pad of the same number."""
    hole = max(pad.GetDrillSizeX(), pad.GetDrillSizeY())
    if hole <= iu(0.3) or hole > iu(0.5):
        return hole <= iu(0.3)
    return pad.GetProperty() == pcbnew.PAD_PROP_HEATSINK or any(
        p.GetAttribute() == pcbnew.PAD_ATTRIB_SMD and p.GetNumber() == pad.GetNumber() and p.HitTest(pad.GetPosition())
        for p in pad.GetParentFootprint().Pads())


def _hole_gap(a, c, need: float) -> float | None:
    """The mm between a part lead's hole and the other one's copper, the smaller one where both are leads; `need` when
    nothing is nearer than that, None when neither is a lead. KiCad's hole_clearance rule measures the other way round
    too, from a via's hole to the pad's copper, for which the limit for vias counts."""
    gaps = []
    for pad, other in ((a, c), (c, a)):
        if not isinstance(pad, pcbnew.PAD) or pad.GetAttribute() != pcbnew.PAD_ATTRIB_PTH or _is_via(pad) or not pad.HasHole():
            continue
        hole, near = pad.GetEffectiveHoleShape(), need
        copper = [other.GetEffectiveShape(x) for x in pad.GetBoard().GetEnabledLayers().CuStack() if other.IsOnLayer(x)]
        if any(s.Collide(hole, iu(need - 0.0005)) for s in copper):
            low, near = 0.0, need
            while near - low > 0.0005:
                mid = (low + near) / 2
                low, near = (low, mid) if any(s.Collide(hole, iu(mid)) for s in copper) else (mid, near)
        gaps.append(near)
    return min(gaps, default=None)


def below_fab_limits(board_path: str, fab: str) -> list[dict]:
    """DRC errors on a copy of the board held to the fab's own limits (data/fabs.json), without the
    project's custom rules file and with KiCad's default severities: the spacing, width and hole
    errors (FAB_LIMIT_CHECKS) the project's DRC doesn't report, because a rule or a severity was
    lowered or because KiCad has no setting for them. [] for a board there are no limits on record for."""
    from ..checks.cli_tools import run_drc
    from ..pcb.rules import _RULE_FIELDS, fab_limits
    limits, _ = fab_limits(board_path, fab)
    if limits is None:
        return []
    src = Path(board_path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        copy = Path(td) / src.name
        shutil.copy2(src, copy)
        pro = src.with_suffix(".kicad_pro")
        if pro.exists():
            shutil.copy2(pro, copy.with_suffix(".kicad_pro"))
        b = load(str(copy))
        ds = b.GetDesignSettings()
        for k, field in _RULE_FIELDS.items():
            if k in limits:
                setattr(ds, field, iu(limits[k]))
        for fp in b.GetFootprints():
            fp.SetLocalClearance(None)      # what the designer keeps free around a part is no limit of the fab's
        for pad in b.GetPads():
            pad.SetLocalClearance(None)
            if pad.GetAttribute() == pcbnew.PAD_ATTRIB_PTH and pad.GetProperty() in (pcbnew.PAD_PROP_NONE, pcbnew.PAD_PROP_HEATSINK):
                pad.SetProperty(pcbnew.PAD_PROP_HEATSINK if _is_via(pad) else pcbnew.PAD_PROP_NONE)
        save(b, str(copy))
        forget(str(copy))
        rules = ["(version 1)"]
        for k, (what, when, layers) in _LIMIT_RULES.items():
            if k in limits:
                only = f'(condition "{when}")' if when else ""
                rules.append(f'(rule "{fab} {k[:-3]}" {layers} {only} (constraint {what} (min {_slack(k, limits[k])}mm)))')
        copy.with_suffix(".kicad_dru").write_text("\n".join(rules) + "\n", encoding="utf-8")
        cpro = copy.with_suffix(".kicad_pro")
        data = json.loads(cpro.read_text(encoding="utf-8"))
        ds_json = data.get("board", {}).get("design_settings", {})
        for k in ("rule_severities", "drc_exclusions"):  # a lowered severity or a GUI exclusion hides a spot too
            ds_json.pop(k, None)
        cpro.write_text(json.dumps(data, indent=2), encoding="utf-8")
        rep = run_drc(str(copy), max_items=None, severity="error", refill_zones=False)
        by = {i.m_Uuid.AsString(): i for i in [*b.GetPads(), *b.GetTracks()]}
    ring = limits.get("part_ring_mm", 0)
    seen, details = set(), []
    for d in rep["details"]:
        ids, items = [i.get("uuid") for i in d["items"]], [i.get("description") for i in d["items"]]
        need = next((limits[k] for k in ("part_hole_to_track_mm", "part_hole_to_inner_mm") if k[:-3] in str(d["description"])), None)
        says = str(d["description"])
        if need and len(ids) == 2 and all(i in by for i in ids):
            gap = _hole_gap(by[ids[0]], by[ids[1]], need)
            if gap is not None:
                if gap >= need:
                    continue
                says = re.sub(r"actual -?[\d.]+ mm", f"actual {gap:.4f} mm", says)
        once = (re.sub(r"actual -?[\d.]+ mm", "", says), *sorted(map(str, ids)))       # KiCad says it once a layer
        if once in seen:
            continue
        seen.add(once)
        details.append({"type": d["type"], "severity": d["severity"], "description": says, "items": items,
                        "at_mm": next((i["at_mm"] for i in d["items"] if i.get("at_mm")), None)})
    return [{**d, "description": str(d["description"]).replace(f"{_slack('part_ring_mm', ring)} mm", f"{ring} mm")}
            for d in details if d.get("type") in FAB_LIMIT_CHECKS]


def _gap(p, q, upto: float) -> float:
    """The copper gap between two pads in mm, looked for up to `upto`."""
    a, c = p.GetEffectiveShape(pcbnew.F_Cu), q.GetEffectiveShape(pcbnew.F_Cu)
    lo, hi = 0.0, upto
    while hi - lo > 0.001:
        mid = (lo + hi) / 2
        lo, hi = (lo, mid) if a.Collide(c, iu(mid)) else (mid, hi)
    return hi if hi == upto else lo


def _ring_advice(fp, need: float, gap: float, found: list[float]) -> str | None:
    """What is wrong with the rings of a part's holes and what would do, or None when no hole of it is under `need` mm.
    gap: what the fab needs between two pads. found: the rings the DRC measured on this part. None too when these are not
    all told by pad size less hole size, as with a hole off the middle of its pad: then the DRC's own words count."""
    thin, sizes, now = {}, [], []
    for p in fp.Pads():
        if p.GetAttribute() != pcbnew.PAD_ATTRIB_PTH or _is_via(p):
            continue
        size, hole = (p.GetSizeX(), p.GetSizeY()), (p.GetDrillSizeX(), p.GetDrillSizeY())
        ring = mm(min(s - h for s, h in zip(size, hole))) / 2
        if ring < need - 0.0005:
            wide = [max(mm(s), math.ceil(round((mm(h) + 2 * need) * 100, 3)) / 100) for s, h in zip(size, hole)]
            big = pcbnew.PAD(p)
            big.SetSize(pcbnew.VECTOR2I(*map(iu, wide)))
            thin[p.m_Uuid.AsString()] = big
            now.append(ring)
            sizes.append(f"{wide[0]:g} x {wide[1]:g} mm for the {' x '.join(f'{mm(h):g}' for h in dict.fromkeys(hole))} mm hole")
    if not thin or len(now) != len(found) or any(abs(a - c) > 0.0006 for a, c in zip(sorted(now), sorted(found))):
        return None
    pads = [thin.get(p.m_Uuid.AsString(), p) for p in fp.Pads() if p.GetAttribute() != pcbnew.PAD_ATTRIB_NPTH]
    gaps = [_gap(p, q, 1.0) for p in thin.values() for q in pads if p.GetNumber() != q.GetNumber()]
    room = ("" if not gaps or min(gaps) >= 1 else f"; the pads then keep {min(gaps):.2f} mm between them, enough ({gap:g} needed)"
            if min(gaps) >= gap else f"; but the pads would then be only {min(gaps):.2f} mm apart ({gap:g} needed): take a part with a wider pitch or thinner leads")
    return (f"the ring around {len(thin)} plated hole(s) is {min(now):.3g} mm, {need:g} is needed; "
            f"pads of {', '.join(dict.fromkeys(sizes))} would do{room}")


def _limit_spots(b, limits: dict, found: list[dict]) -> list[dict]:
    """The DRC's findings below the fab's limits as [{name, text, parts}]: a part's thin rings once, under its footprint's
    name. parts: those a spot lies wholly within, so it can be accepted for them; none when a track or an area is in it."""
    fps: dict[str, list] = {}
    for fp in b.GetFootprints():
        fps.setdefault(fp.GetReference(), []).append(fp)
    rings, seen = {}, []
    for d in found:
        items = [str(i) for i in d.get("items") or []]
        refs = [m[1] if (m := re.search(r"\bpad\b.* of (\S+)(?: on \S+)?$", i, re.I)) else None for i in items]
        # a reference two parts share names neither
        parts = sorted(set(refs)) if refs and all(len(fps.get(x, ())) == 1 for x in refs) else []
        seen.append((d, items, parts))
        if d["type"] == "annular_width" and parts:
            m = re.search(r"actual ([\d.e+-]+) mm", str(d["description"]))
            rings.setdefault(parts[0], []).append(float(m[1]) if m else -1.0)
    advice = {ref: _ring_advice(fps[ref][0], limits["part_ring_mm"], limits.get("min_clearance_mm", 0.0), got) for ref, got in rings.items()}
    out = [{"name": str(fps[ref][0].GetFPID().GetLibItemName()) or "no footprint name", "text": text, "parts": [ref]}
           for ref, text in advice.items() if text]
    for d, items, parts in seen:
        if d["type"] == "annular_width" and parts and advice[parts[0]]:
            continue
        out.append({"name": "", "text": f"{d['type']}: {d['description']} ({', '.join(items)})", "parts": parts})
    return sorted(out, key=lambda x: not x["name"])


def _spots_text(spots: list[dict]) -> str:
    """The spots in words, the parts of one footprint with the same fault together."""
    same: dict[tuple, list[str]] = {}
    for x in spots:
        same.setdefault((x["name"], x["text"]), []).extend(x["parts"])
    told = [f"{', '.join(sorted(parts, key=_natkey))} ({name}): {text}" if name else text for (name, text), parts in same.items()]
    return "; ".join(told[:8]) + (f"; and {len(told) - 8} more" if len(told) > 8 else "")


def _told(said: list, n: int) -> str:
    """The first n of them in words, and how many more the blocker's `all` has."""
    return "; ".join(map(str, said[:n])) + (f"; and {len(said) - n} more, in `all`" if len(said) > n else "")


def _all(said: list, n: int) -> dict:
    return {"all": said} if len(said) > n else {}


def _limits_blocker(spots: list[dict], fab: str, held_to: str) -> dict:
    parts = sorted({p for x in spots for p in x["parts"]}, key=_natkey)
    one = f", or for single parts waive={[f'fab_limits:{p}' for p in parts[:6]]}" if parts else ""
    return {"code": "fab_limits", "spots": spots, "held_to": held_to,
            "why": f"{len(spots)} spot(s) are below {fab}'s published limits for {held_to}. That is what the fab says it can make, not a "
                   f"finding that the board will fail; the project's DRC doesn't report them as errors: {_spots_text(spots)}",
            "fix": f"fix the board or the footprint to the fab's limits; to order it as it is{one}, waive=['fab_limits'] for all of it, "
                   "once the fab confirms it can make it"}


def _key(d: dict) -> tuple:
    return d.get("type"), tuple(d.get("items") or ())


def _label_of(item: str) -> str | None:
    """The part a DRC item's text belongs to ('Reference field of C11' -> 'C11'), or free board text."""
    m = re.match(r"(?:Reference|Value) field of (\S+)", item)
    return m.group(1) if m else item if item.startswith("PCB text") else None


# every check fab_package makes; each name is also its waive code
CHECKS = ("outline", "empty", "unsourced", "erc", "parity", "drc", "unrouted", "silk_labels", "silk_edge", "fab_limits", "zones")


def _gate(board_path: str, fab: str) -> tuple[list[dict], dict, dict[str, dict]]:
    """(what is wrong, facts about the board, how each of CHECKS ended). Every check is made whatever
    the user waives, so what they accept is found and stays on record."""
    from ..checks.cli_tools import DRC_ERROR_KINDS, PARITY_KINDS, SILK_KINDS, counts, not_reported, run_drc, run_erc
    blockers, facts = [], {}
    gaps: dict[str, str] = {}   # check -> why it could not be made
    b = load(board_path)
    bb = b.GetBoardEdgesBoundingBox()
    from ..pcb.layout import _outline
    x0, y0, x1, y1 = (_outline(b) or {}).get("bbox") or [mm(v) for v in (bb.GetLeft(), bb.GetTop(), bb.GetRight(), bb.GetBottom())]
    facts["size_mm"] = [round(x1 - x0, 3), round(y1 - y0, 3)]       # the edge itself: no half line width each side
    facts["layers"] = b.GetCopperLayerCount()
    facts["footprints"] = len(b.GetFootprints())
    if bb.GetWidth() <= 0:
        blockers.append({"code": "outline", "why": "no Edge.Cuts outline", "fix": "set_board_outline"})
    if not b.GetFootprints():
        blockers.append({"code": "empty", "why": "no footprints", "fix": "sync_pcb_from_schematic"})
    unsourced = unsourced_footprints(b, Path(board_path).parent)
    if unsourced:
        blockers.append({"code": "unsourced", "why": f"project footprints with no datasheet: {unsourced}",
                         "fix": "hold each against its part's drawing: name the datasheet in its Datasheet property if it is right, redraw it "
                                "with create_footprint(..., datasheet=..., overwrite=True) and update it on the board if not; or "
                                "waive=['unsourced']"})
    sch = Path(board_path).with_suffix(".kicad_sch")
    checked = meanwhile(run_drc, board_path, max_items=None, refill_zones=False)
    erc, meant = None, []
    if panel := not sch.exists() and _is_panel(b):
        gaps["erc"] = "a panel has no schematic of its own: check the single board with check_board"
    elif not sch.exists():
        gaps["erc"] = f"no schematic beside the board ({sch.name})"
    else:
        try:
            erc = run_erc(str(sch), max_items=None)
        except RuntimeError as e:   # a schematic KiCad cannot read: parity refuses the order over it
            gaps["erc"] = f"KiCad could not run it: {e}"
    if erc is not None:
        if off := not_reported(erc.get("ignored_by_project", [])):
            gaps["erc"] = off
        from ..checks.design_check import joins_two_nets
        errs = [d for d in erc["details"] if counts(d) or joins_two_nets(d)]
        meant += [("erc", d) for d in erc["details"] if d["severity"] == "error" and d.get("excluded")]
        facts["erc"] = {"violations": erc["violations"], "errors": len(errs)}
        if errs:
            blockers.append({"code": "erc", "why": f"{len(errs)} ERC error(s): {_told([d['description'] for d in errs], 3)}",
                             **_all([d['description'] for d in errs], 3), "fix": "fix the schematic, or waive=['erc']" + (
                                 "; two nets joined on purpose: exclude that message in KiCad's ERC" if any(map(joins_two_nets, errs)) else "")})
    from ..pcb.rules import fab_limits
    limits, held_to = fab_limits(board_path, fab)
    under = below_fab_limits(board_path, fab) if limits else []
    drc = checked.result()
    errs = [d for d in drc["details"] if counts(d)]
    meant += [("drc", d) for d in drc["details"] if d["severity"] == "error" and d.get("excluded")]
    facts["drc"] = {"violations": drc["violations"], "errors": len(errs), "unconnected": drc["unconnected"],
                    "schematic_parity": drc["schematic_parity"]}
    off = drc.get("ignored_by_project", [])
    for check, kinds in (("drc", set(DRC_ERROR_KINDS) - {"unconnected_items"}), ("unrouted", ["unconnected_items"]),
                         ("silk_labels", SILK_KINDS), ("silk_edge", ["silk_edge_clearance"])):
        if why := not_reported([k for k in off if k in kinds]):
            gaps[check] = why
    if errs:
        kinds = sorted({d["type"] for d in errs})
        blockers.append({"code": "drc", "why": f"DRC errors: {kinds}", "fix": "fix them, or waive=['drc']"})
    if drc.get("schematic_parity_not_checked"):
        gaps["parity"] = gaps["erc"] if panel else drc["schematic_parity_not_checked"]
    # KiCad calls each of these a warning; the order would be for another circuit than the one drawn
    said, read_only = differences(drc, b, sch)
    if read_only:
        facts["reads_differently"] = {"count": len(read_only), "first": read_only[:3]}
    if said:
        blockers.append({"code": "parity", "why": f"{len(said)} difference(s) between the board and its schematic: {_told(said, 6)}",
                         **_all(said, 6), "fix": "sync_pcb_from_schematic (or correct the schematic), then check the routing; "
                                "or waive=['parity']"})
    # the one check whose absence blocks: nothing says this board is the drawn circuit. A symbol field left
    # out of the comparison is only told: those that go into the order were compared above
    elif not panel and (drc["schematic_parity"] is None or any(k in PARITY_KINDS and k != "footprint_symbol_field_mismatch" for k in off)):
        how = "not" if drc["schematic_parity"] is None else "only partly"
        blockers.append({"code": "parity", "why": f"the board could {how} be compared with its schematic: {gaps['parity']}",
                         "fix": "put the schematic beside the board under the same name (and let the project report "
                                "every difference), or waive=['parity'], as for a board that never had one"})
    labels = sorted({_label_of(i) for d in drc["details"] if d["type"] in SILK_KINDS
                     for i in d.get("items") or ()} - {None})
    if labels:   # the fab cuts silk off pads and the edge: a clipped label is unreadable
        blockers.append({"code": "silk_labels", "why": f"labels on pads, on other silk or past the board edge: {_told(labels, 12)}",
                         **_all(labels, 12), "fix": "tidy_silkscreen (after the last placement and routing), or waive=['silk_labels']"})
    drawn = sorted({m.group(1) for d in drc["details"] if d["type"] == "silk_edge_clearance"
                    for i in d.get("items") or () if (m := re.match(r"\w+ of (\S+) on \S+Silkscreen", i))})
    if drawn:   # a part's own outline drawn past the edge, as an edge connector's often is
        blockers.append({"code": "silk_edge", "why": f"silk of {drawn} runs past the board edge, where the fab cuts it off",
                         "fix": "tidy_silkscreen cuts a part's straight lines at the edge; a curve is trimmed in a copy of "
                                "the footprint (fp_delete_graphic, fp_add_graphic); or waive=['silk_edge']"})
    if drc["unconnected"]:
        blockers.append({"code": "unrouted", "why": f"{drc['unconnected']} unrouted connection(s)",
                         "fix": "route_board, or waive=['unrouted']"})
    if limits is None:
        gaps["fab_limits"] = held_to
    else:
        facts["fab_limits"] = {"held_to": held_to, "source": fab_entry(fab, board_path).get("source", "not given")}
        seen = {_key(d) for d in errs}  # a spot lowered to a warning is still hidden
        hidden = [d for d in under if _key(d) not in seen]
        if hidden:
            blockers.append(_limits_blocker(_limit_spots(b, limits, hidden), fab, held_to))
    try:
        if stale := _outdated_zones(board_path):
            blockers.append({"code": "zones", "why": f"{len(stale)} copper area(s) are not filled as the board is now: {_told(stale, 6)}",
                             **_all(stale, 6), "fix": "fill_zones, then run this again (the DRC and the Gerbers use the saved fill); or waive=['zones']"})
    except RuntimeError as e:
        gaps["zones"] = f"the copper areas could not be filled again to compare: {e}"
    if meant:       # the way KiCad itself has of accepting one: told, and no reason to refuse
        facts["excluded_in_kicad"] = [{"code": code, "why": f"{len(said)} error(s) excluded in KiCad: {_told(said, 3)}"} for code in ("erc", "drc")
                                      if (said := [f"{d['description']} ({'; '.join(map(str, d.get('items') or ()))})" for c, d in meant if c == code])]
    failed = {x["code"] for x in blockers if x["code"] != "parity" or said}
    return blockers, facts, {c: verdict(c in failed, gaps.get(c)) for c in CHECKS}


@mcp.tool()
def fab_package(board_path: str, fab: str = "jlcpcb", assembly: bool = True, waive: list[str] | None = None,
                out_dir: str | None = None) -> dict:
    """Build the order package for a fab in one call: runs ERC + DRC first and refuses on ERC errors,
    DRC errors, unrouted connections, a board that differs from its schematic, a missing outline or an
    empty board (each with the fix), then
    writes <project>/fab/<fab>/: Gerbers + drill files zipped, and with assembly=True a BOM CSV and a
    placement (CPL) CSV in the fab's upload format, and PLACEMENT.txt (each part's angle in KiCad and in the CPL, and why).
    left_out names the footprints that are not placed, and why.
    fab: 'jlcpcb' (Protel Gerbers, 'Comment,Designator,Footprint,LCSC Part #' BOM, JLC CPL with the
    community rotation-correction table; EasyEDA/LCSC-library footprints are left unrotated), 'oshpark' (no assembly:
    Gerbers alone), 'pcbway', 'generic' (plain formats, no limits checked), or a fab described in boardman_fabs.json
    beside the board (fields as in kicad_mcp/data/fabs.json).
    Part numbers come from an 'LCSC' field on the symbol/footprint (set_symbol_field(ref,'LCSC','C25804')).
    Per-part fixes: 'JLC Rotation Offset' (degrees) / 'JLC Position Offset' ('x,y' mm from the middle of its pads, as the
    footprint is drawn: x right, y down; it turns with the part) fields, or a
    jlc_rotations.json in the project folder. waive: 'erc','drc','unrouted','outline','empty',
    'parity' (a part, value, footprint or net on the board that is not the schematic's, or no schematic to
    compare it with; a panel has none and is only told as not checked),
    'unsourced' (a project footprint naming no datasheet), 'silk_labels' (a reference or value on a pad,
    on other silk or past the edge: the fab clips it unreadable; tidy_silkscreen fixes it), 'silk_edge' (a part's own silk drawn past the board edge), 'fab_limits' (a spot below what the fab can make
    with this layer count and copper weight, that the project's DRC doesn't report as an error; 'fab_limits:Q1' accepts only what lies within part Q1) or 'all' -- only for problems the user
    knowingly accepts ('zones': a copper area whose saved fill is out of date). checks says how each of these ended: passed, failed or not checked; not_checked
    lists the ones not (fully) made and why, accepted the waived problems found, check_board how check_board
    last ended on exactly this board, schematic and intent (not checked: it wasn't run on this version). None of
    these stops the package: tell the user about all three. Writes fab-manifest.json with the design's hashes and the same
    lists; check_board flags a package under <project>/fab/ once the board changes. A refusal names the earlier
    packages still on disk in old_packages and puts a note into each one made from another version."""
    entry = fab_entry(fab, board_path)
    fab, prof = fab.lower(), order(entry)
    w = set(waive or [])
    if "all" in w:
        w = set(CHECKS)
    found, facts, checks = _gate(board_path, fab)
    one = {c.partition(":")[2] for c in w if c.startswith("fab_limits:")}       # accepted for these parts only
    blockers, accepted = [], list(facts.pop("excluded_in_kicad", []))
    for x in found:
        spots = x.pop("spots", [])
        held_to = x.pop("held_to", "")
        if x["code"] in w:
            accepted.append({"code": x["code"], "why": x["why"]})
            continue
        if taken := [t for t in spots if t["parts"] and one.issuperset(t["parts"])]:
            parts = sorted({p for t in taken for p in t["parts"]}, key=_natkey)
            accepted.append({"code": x["code"], "parts": parts, "why": f"accepted by you for {', '.join(parts)} only: {_spots_text(taken)}"})
            spots = [t for t in spots if t not in taken]
            if not spots:
                continue
            x = _limits_blocker(spots, fab, held_to)
            del x["spots"], x["held_to"]
        blockers.append(x)
    from ..checks.design_check import design_files, last_check
    pcb = Path(board_path)
    out = Path(out_dir) if out_dir else pcb.parent / "fab" / fab
    reviewed, replaced = last_check(board_path), None
    if blockers:
        old = _left_behind(pcb, out)
        return {"ok": False, "blocked_by": blockers, "board": facts, "checks": checks, "not_checked": unchecked(checks),
                "check_board": reviewed, **({"old_packages": old} if old else {}),
                "note": "Nothing was exported. Fix these or pass waive=[codes] for what you accept."
                        + "".join(f" {o['dir']} still holds an earlier package ({', '.join(o['files'])}), {o['why']}"
                                  + ("." if o["outdated"] is False else ": do not order it.") for o in old)}

    if alien := _foreign(out):
        raise ValueError(f"{out} holds files that fab_package did not put there ({', '.join(alien[:5])}{', ...' if len(alien) > 5 else ''}), "
                         "and a new package replaces the whole folder: move them, or give out_dir a new or empty folder")
    if theirs := _others(pcb, out):
        raise ValueError(f"{out} holds the order package of another board, {theirs}, and a new package replaces the whole folder: give out_dir a folder of this "
                         "board's own, or delete that package first if it is not wanted any more")
    with contextlib.suppress(OSError, ValueError, AttributeError):
        if (was := json.loads((out / MANIFEST).read_text(encoding="utf-8")).get("board", pcb.name)) != pcb.name:
            replaced = f"This package took the place of one made from {was}, which is no longer there"
    made_from = design_files(pcb.with_suffix(".kicad_sch"), pcb) if pcb.with_suffix(".kicad_sch").exists() else {pcb.name: _sha(pcb)}
    if out.exists():
        shutil.rmtree(out)
    gdir = out / "gerbers"
    gdir.mkdir(parents=True)
    (out / MANIFEST).write_text(json.dumps({"board": pcb.name, "board_at": _place(pcb, out)}), encoding="utf-8")      # an export that breaks off is still known as ours
    b = load(board_path)
    copper = [pcbnew.BOARD.GetStandardLayerName(l) for l in b.GetEnabledLayers().CuStack()]      # a name of the board's own may hold a comma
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
           "checks": checks, "not_checked": unchecked(checks), "accepted": accepted, "waived": sorted(w), "check_board": reviewed, "notes": list(prof["notes"])}
    if replaced:
        res["notes"].append(replaced)
    if reviewed["passed"] is not True:
        wrong = reviewed.get("failures", [])
        more = f"; and {len(wrong) - 3} more" if len(wrong) > 3 else ""
        res["notes"].append(" ".join([f"check_board: {reviewed['status']}.", *([f"{'; '.join(wrong[:3])}{more}."] if wrong else []),
                                      *([reviewed["why"]] if reviewed.get("why") else [])]))
    if by_hand := changed_by_hand(b, pcb.with_suffix(".kicad_sch"), pcb.parent):
        res["changed_by_hand"] = by_hand
        res["notes"].append(f"{len(by_hand)} thing(s) were changed on the board alone and go into the order so, in changed_by_hand: {'; '.join(by_hand[:3])}. Tell the user, "
                            "who knows whether each is meant")
    missing_layers = [l for l in ("Edge_Cuts", "F_Cu") if not any(l in f.name for f in files)]
    if missing_layers or not any(f.suffix.lower() in (".drl", ".xln") for f in files):
        res["warning"] = f"check the Gerber set: missing {missing_layers or 'drill file'}"

    if assembly and not prof["assembly"]:
        res["notes"].append(f"No BOM or placement file: {entry['name']} has no assembly service on record.")
    elif assembly:
        rules = _rules(pcb.parent)
        groups = bom_lines(b)
        no_part = sorted((r for (_, _, part), refs in groups.items() if not part for r in refs), key=_natkey)
        rows, corrected = [], []
        for fp in sorted(b.GetFootprints(), key=lambda f: f.GetReference()):
            if _not_placed(fp):
                continue
            row = _placement(fp, rules, prof)
            rows.append(row)
            if row["correction"]:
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
                    "rotation_corrections": first(corrected, 40), "left_out": (left := _left_out(b))})
        (out / PLACEMENT_NOTE).write_text(_placement_sheet(rows, left, fab), encoding="utf-8")
        if corrected or any(r["check"] for r in rows):
            res["notes"].append(f"{PLACEMENT_NOTE} lists how each part is turned for {fab}: compare it with the fab's preview before paying.")
        res["notes"] += [
            f"{r['ref']}: to be checked in the fab's preview before paying: {r['check']}" for r in rows if r["check"]]
        if no_part:
            res["parts_without_part_number"] = no_part
            res["notes"].append(f"{len(no_part)} part(s) have no LCSC number; the fab will ask you to pick "
                                "them. Add one with set_symbol_field(ref, 'LCSC', 'C...') and re-sync.")
        tht = [fp.GetReference() for fp in b.GetFootprints() if _assembled(fp) and fp.GetAttributes() & pcbnew.FP_THROUGH_HOLE]
        if tht:
            res["notes"].append(f"Through-hole parts {', '.join(tht)} are hand-soldered at extra cost by most assembly services.")
    (out / MANIFEST).write_text(json.dumps({"board": pcb.name, "board_at": _place(pcb, out), "board_sha256": _sha(pcb), "fab": fab,
                                            "waived": sorted(w), "accepted": accepted,
                                            "not_checked": unchecked(checks), "check_board": reviewed,
                                            "made_from": made_from,
                                            "files": sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())}, indent=1), encoding="utf-8")
    cheap = prof.get("cheapest_up_to_mm")
    if cheap and max(facts["size_mm"]) > cheap:
        res["notes"].append(f"Board is larger than {cheap:g}x{cheap:g} mm: outside {entry['name']}'s cheapest price tier.")
    return res


# fields that tell two parts of one value and footprint apart, by the names people give them (letters and digits alone)
_MPN = re.compile(r"MPN?|(MANUFACTURER|MANF|MFR|MFG)\w*(PART|PN)\w*|PARTN(O|UM|UMBER)|\w+(PARTN(O|UM|UMBER)|PN|SKU)|ORDERCODE|DIGIKEY|MOUSER|FARNELL")
_ASKED = re.compile(r"MANUFACTURER|MANF|MFR|MFG|TOLERANCE|VOLTAGE(RATING)?|RATEDVOLTAGE|POWER(RATING)?|DIELECTRIC|TEMPCO")
_DRAWN = re.compile(r",[^,]*\b(symbol|shape)\b[^,]*")        # how the symbol looks: "Resistor, small US symbol" is a resistor


def _told_apart(fp) -> tuple[str, dict]:
    """(its maker's or a dealer's part numbers, {what else tells it from a like part: maker, tolerance ..., and "kind": the symbol's description})."""
    fields = {re.sub(r"[^A-Z0-9]", "", f.GetName().upper()): f.GetText().strip() for f in fp.GetFields()}
    fields = {k: v for k, v in fields.items() if v and v != "~"}
    lcsc = {re.sub(r"[^A-Z0-9]", "", n.upper()) for n in _PART_FIELDS}
    said = {k: re.sub(r"[\s±]", "", v).upper() for k, v in fields.items() if _ASKED.fullmatch(k)}
    if (text := _DRAWN.sub("", fields.get("DESCRIPTION", "")).strip()) and fields["DESCRIPTION"] != fp.GetLibDescription():
        said["kind"] = text         # the footprint's own description says nothing of the part
    mpn = [v for k, v in sorted(fields.items()) if _MPN.fullmatch(k) and k not in lcsc]
    return next((v for k, v in sorted(fields.items()) if k == "MPN"), "") or " ".join(mpn), said


def bom_lines(b) -> dict[tuple, list[str]]:
    """The assembled parts of a loaded board grouped into BOM lines: {(value, footprint, part number):
    [refs]}, refs in natural order, lines ordered by their first ref. Parts of one value and footprint that something else tells apart (a thermistor among
    the resistors: _told_apart, or without that the letters of the reference) are lines of their own. Without the fab's part number the value is all it has to
    choose a part by, so there it holds what tells the line's parts from others and what is asked of any of them: the maker's number, or else the tolerance, the voltage
    and the like. With one, the value of all but the largest line of that number says what differs."""
    groups: dict[tuple, list] = {}
    for fp in sorted(b.GetFootprints(), key=lambda f: _natkey(f.GetReference())):
        if _assembled(fp):
            mpn, said = _told_apart(fp)
            part = _field(fp, _PART_FIELDS)
            if part or mpn:
                said.pop("kind", None)      # one number is one part, whatever it is drawn as
            else:
                said["prefix"] = re.match(r"\D*", fp.GetReference())[0]
            if part:
                mpn, said = "", {**said, **({"mpn": mpn.upper()} if mpn else {})}       # the fab's own number: one with no other beside it is still the same part
            groups.setdefault((fp.GetValue(), fp.GetFPID().GetLibItemName().wx_str(), part), []).append((fp.GetReference(), mpn, said))

    def agree(mine: dict, its: dict) -> bool:
        """Nothing that both of them say differs; the letters of the reference count where one has no description."""
        both = mine.keys() & its.keys() - ({"prefix"} if "kind" in mine and "kind" in its else set())
        return all(mine[k] == its[k] for k in both)
    lines: dict[tuple, list] = {}
    for (value, name, part), rows in groups.items():
        kinds: list = []            # [(mpn, what is said of its parts, [refs], what the first of them said)]
        for ref, mpn, said in sorted(rows, key=lambda r: -len(r[2])):
            fit = [k for k in kinds if k[0].upper() == mpn.upper() and agree(said, k[1])]
            if home := next((k for k in fit if k[3] == said), fit[0] if len(fit) == 1 else None):
                home[1].update({**said, **home[1]})
                home[2].append(ref)
            else:                   # like none, or like several: which one isn't known, so it is told
                kinds.append((mpn, dict(said), [ref], said))
        kinds.sort(key=lambda k: (-len(k[2]), _natkey(min(k[2], key=_natkey))))
        for n, (mpn, said, refs, _) in enumerate(kinds):
            label, usual = value, kinds[0]
            if part:
                told = (*(v for k, v in said.items() if usual[1].get(k) != v), f"({refs[0]})") if n else ()
            else:
                there = re.sub(r"±|(?<=\d)\s+(?=%|[A-Za-z]+\b)", "", value).upper().replace(",", " ").split()
                asked = [mpn] if mpn else [v for k, v in said.items() if k not in ("kind", "prefix")]
                label = " ".join([value, *(v for v in asked if re.sub(r"[\s±]", "", v).upper() not in there)]).strip()
                if not mpn and said.get("kind") and len({k[1].get("kind") for k in kinds if not k[0]}) > 1:
                    label = f"{label} {said['kind']}"       # on every line of them: a board can hold more thermistors than resistors
                told = (*([said["prefix"]] if "prefix" in said and said["prefix"] != usual[1].get("prefix") else []), f"({min(refs, key=_natkey)})")
            for more in told if part or (label, name, part) in lines or label != value and (label, name, part) in groups else ():
                label = f"{label} {more}".strip()
                if (label, name, part) not in lines and (label, name, part) not in groups:
                    break
            lines[label, name, part] = sorted(refs, key=_natkey)
    return dict(sorted(lines.items(), key=lambda kv: _natkey(kv[1][0])))


def _natkey(ref: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", ref)]

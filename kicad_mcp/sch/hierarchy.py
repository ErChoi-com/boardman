"""Hierarchical schematics: sub-sheets, sheet pins, and the instance paths that tie them together.

File format checked against KiCad 10's own demos (pic_programmer): a sub-sheet file has no
(sheet_instances); its symbols carry (instances (project P (path "/<root uuid>/<sheet uuid>" ...)));
the parent's (sheet ...) block holds Sheetname/Sheetfile, pins, and its own page instances.
Ideas from mixelpixx/KiCAD-MCP-Server python/commands/schematic_hierarchy.py (MIT).
"""
from __future__ import annotations

import re
import uuid as _uuidlib
from pathlib import Path

from ..kicad import sexpr as S
from ..app import check_not_open, mcp

_SHEET_SHAPES = ("input", "output", "bidirectional", "tri_state", "passive")


def _uuid() -> str:
    return str(_uuidlib.uuid4())


def _file_uuid(path: Path) -> str:
    m = re.search(r'^\t\(uuid "([^"]+)"\)', path.read_text(encoding="utf-8"), re.M)
    if not m:
        raise ValueError(f"{path.name} has no top-level uuid")
    return m.group(1)


def project_root(path) -> Path:
    """The project's root schematic: <name>.kicad_sch next to <name>.kicad_pro, else the file itself."""
    p = Path(path).resolve()
    for pro in p.parent.glob("*.kicad_pro"):
        root = pro.with_suffix(".kicad_sch")
        if root.exists():
            return root
    return p


def sheet_blocks(text: str) -> list[dict]:
    """Top-level (sheet ...) blocks of a schematic file: name, file, uuid, at, size, pins, span."""
    out = []
    for s, e in S.top_level_blocks(text, "sheet"):
        t = S.parse(text[s:e])
        props = {p[1]: p[2] for p in S.find(t, "property")}
        at, size = S.first(t, "at"), S.first(t, "size")
        pins = []
        for p in S.find(t, "pin"):
            pa = S.first(p, "at")
            pins.append({"name": p[1], "shape": str(p[2]), "x_mm": float(pa[1]), "y_mm": float(pa[2]),
                         "angle": float(pa[3]) if len(pa) > 3 else 0.0})
        out.append({"name": props.get("Sheetname") or props.get("Sheet name"),
                    "file": props.get("Sheetfile") or props.get("Sheet file"),
                    "uuid": S.first(t, "uuid")[1], "x_mm": float(at[1]), "y_mm": float(at[2]),
                    "w_mm": float(size[1]), "h_mm": float(size[2]), "pins": pins, "span": (s, e)})
    return out


def tree(root: Path | None = None, start=None) -> list[dict]:
    """Walk the hierarchy from the root: [{file, path (instance path), name, depth}]. A sheet file used
    twice appears twice with different paths."""
    root = Path(root or project_root(start)).resolve()
    out = []

    def walk(f: Path, path: str, name: str, depth: int, seen: tuple):
        out.append({"file": f, "path": path, "name": name, "depth": depth})
        if not f.exists() or depth > 20:
            return
        for b in sheet_blocks(f.read_text(encoding="utf-8")):
            child = (f.parent / b["file"]).resolve()
            if child in seen:
                continue
            walk(child, f"{path}/{b['uuid']}", b["name"], depth + 1, seen + (child,))

    walk(root, "/" + _file_uuid(root), "Root", 0, (root,))
    return out


def instance_paths(sch_file) -> tuple[str, list[str]]:
    """(project name, instance paths) for symbols placed in sch_file."""
    f = Path(sch_file).resolve()
    root = project_root(f)
    paths = [n["path"] for n in tree(root) if n["file"] == f]
    if not paths:  # stand-alone file or not linked yet
        paths = ["/" + _file_uuid(f)]
    return root.stem, paths


def used_refs(start, text: str | None = None) -> set[str]:
    """Every reference used anywhere in the project (all sheets, all instances). text: what the sheet `start` holds now,
    where it isn't on disk yet."""
    refs = set()
    files = {n["file"] for n in tree(start=start)} | {Path(start).resolve()}
    for f in files:
        if text is not None and f == Path(start).resolve():
            refs.update(re.findall(r'\(reference "([^"]+)"\)', text))
        elif f.exists():
            refs.update(re.findall(r'\(reference "([^"]+)"\)', f.read_text(encoding="utf-8")))
    return refs


def symbol_places(start) -> dict[str, list]:
    """{reference: [sheet instance path, x, y]} (mm) of every part drawn in the project, on whichever sheet: the first
    unit of a part drawn in several, power symbols left out."""
    out, blocks = {}, {}
    for n in tree(start=start):
        f = n["file"]
        if f not in blocks:
            text = f.read_text(encoding="utf-8") if f.exists() else ""
            blocks[f] = [text[s:e] for s, e in S.top_level_blocks(text, "symbol")]
        for block in blocks[f]:
            refs = dict(re.findall(r'\(path "([^"]+)"\s*\(reference "([^"]+)"\)', block))
            at = re.search(r"\(at ([-\d.]+) ([-\d.]+)", block)
            ref = refs.get(n["path"])
            if at and ref and not ref.startswith("#"):
                out.setdefault(ref, [n["path"], float(at[1]), float(at[2])])
    return out


def _next_page(root: Path) -> int:
    pages = [1]
    for n in tree(root):
        if n["file"].exists():
            pages += [int(p) for p in re.findall(r'\(page "(\d+)"\)', n["file"].read_text(encoding="utf-8"))]
    return max(pages) + 1


def _empty_sheet(path: Path, paper: str = "A4"):
    path.write_text(
        f'(kicad_sch\n\t(version 20250114)\n\t(generator "kicad_mcp")\n\t(uuid "{_uuid()}")\n'
        f'\t(paper "{paper}")\n\t(lib_symbols)\n)\n', encoding="utf-8")


def _insert_top(text: str, block: str) -> str:
    m = re.search(r"\n\t\((sheet_instances|embedded_fonts)", text)
    i = m.start() + 1 if m else text.rstrip().rfind(")")
    return text[:i] + "\t" + block.strip() + "\n" + text[i:]


def _eff(size=1.27, justify=None, hide=False):
    j = f"\n\t\t\t\t(justify {justify})" if justify else ""
    h = "\n\t\t\t\t(hide yes)" if hide else ""
    return f"(effects\n\t\t\t\t(font\n\t\t\t\t\t(size {size} {size})\n\t\t\t\t){j}{h}\n\t\t\t)"


def fix_instances(start) -> list[str]:
    """Give every placed symbol one (path ...) entry per use of its sheet, numbering references so
    each instance of a reused sheet gets its own (R1 in one copy, R5 in the other). Returns files changed."""
    root = project_root(start)
    nodes = tree(root)
    by_file: dict[Path, list[str]] = {}
    for n in nodes:
        by_file.setdefault(n["file"], []).append(n["path"])
    project = root.stem
    used = used_refs(root)
    given: dict[tuple, str] = {}  # (sheet path, original ref) -> new ref: every unit of a part shares it
    changed = []
    for f, paths in by_file.items():
        if not f.exists():
            continue
        text = f.read_text(encoding="utf-8")
        new = text
        for s, e in reversed(list(S.top_level_blocks(text, "symbol"))):
            block = text[s:e]
            m = re.search(r"\(instances\b", block)
            if not m:
                continue
            have = dict(re.findall(r'\(path "([^"]+)"\s*\(reference "([^"]+)"\)', block))
            missing = [p for p in paths if p not in have]
            stale = [p for p in have if p not in paths]
            if not missing and not stale:
                continue
            ref0 = next(iter(have.values()), None) or re.search(r'\(property "Reference" "([^"]+)"', block).group(1)
            unit = (re.search(r"\(unit (\d+)\)", block) or [None, "1"])[1]
            entries, spare, mine = [], [have[p] for p in stale], set(have[p] for p in paths if p in have)
            for p in paths:
                ref = have.get(p)
                if ref is None:
                    if spare:                      # sheet re-linked: keep the reference it had
                        ref = spare.pop(0)
                    elif not mine:                 # first instance keeps the symbol's own reference
                        ref = ref0
                    elif (p, ref0) in given:       # another unit of a part already renumbered
                        ref = given[(p, ref0)]
                    else:                          # another copy of a reused sheet: next free number
                        pre = re.match(r"(#?[A-Za-z_]+)", ref0).group(1)
                        k = 1
                        while f"{pre}{k}" in used:
                            k += 1
                        ref = f"{pre}{k}"
                    given[(p, ref0)] = ref
                    used.add(ref)
                mine.add(ref)
                entries.append(f'\t\t\t\t(path "{p}"\n\t\t\t\t\t(reference "{ref}")\n\t\t\t\t\t(unit {unit})\n\t\t\t\t)')
            ie = S.block_end(block, m.start())
            inst = f'(instances\n\t\t\t(project "{project}"\n' + "\n".join(entries) + "\n\t\t\t)\n\t\t)"
            block = block[:m.start()] + inst + block[ie:]
            new = new[:s] + block + new[e:]
        if new != text:
            check_not_open(f)
            f.write_text(new, encoding="utf-8")
            changed.append(str(f))
    return changed


# ----------------------------------------------------------------------------- tools
@mcp.tool()
def add_sheet(schematic_path: str, name: str, x_mm: float = 50.8, y_mm: float = 50.8, width_mm: float = 30.48,
              height_mm: float = 20.32, file: str | None = None) -> dict:
    """Add a hierarchical sub-sheet to a schematic. Creates <file> (default '<name>.kicad_sch' next to
    the parent) if it doesn't exist, or reuses an existing sheet file (a second copy of the same
    circuit). Then: put parts on the sub-sheet with the usual tools (schematic_path = the sub-sheet
    file), and connect it with add_sheet_pin. ERC, get_netlist and sync_pcb_from_schematic always
    work on the whole project, whichever sheet you pass them."""
    parent = Path(schematic_path).resolve()
    check_not_open(parent)
    if any(b["name"] == name for b in sheet_blocks(parent.read_text(encoding="utf-8"))):
        raise ValueError(f"{parent.name} already has a sheet named {name!r}")
    child = (parent.parent / (file or f"{name}.kicad_sch")).resolve()
    created = not child.exists()
    if created:
        _empty_sheet(child)
    root = project_root(parent)
    project, parent_paths = instance_paths(parent)
    page = _next_page(root)
    rel = child.relative_to(parent.parent).as_posix() if child.is_relative_to(parent.parent) else str(child)
    x, y, w, h = (round(v / 1.27) * 1.27 for v in (x_mm, y_mm, width_mm, height_mm))
    inst = "\n".join(f'\t\t\t\t(path "{p}"\n\t\t\t\t\t(page "{page + i}")\n\t\t\t\t)' for i, p in enumerate(parent_paths))
    block = (
        f"(sheet\n\t\t(at {S.fmt(x)} {S.fmt(y)})\n\t\t(size {S.fmt(w)} {S.fmt(h)})\n\t\t(exclude_from_sim no)\n"
        f"\t\t(in_bom yes)\n\t\t(on_board yes)\n\t\t(dnp no)\n\t\t(fields_autoplaced yes)\n"
        f"\t\t(stroke\n\t\t\t(width 0.1524)\n\t\t\t(type solid)\n\t\t)\n\t\t(fill\n\t\t\t(color 0 0 0 0.0000)\n\t\t)\n"
        f'\t\t(uuid "{_uuid()}")\n'
        f'\t\t(property "Sheetname" {S.q(name)}\n\t\t\t(at {S.fmt(x)} {S.fmt(round(y - 0.7116, 4))} 0)\n'
        f'\t\t\t{_eff(justify="left bottom")}\n\t\t)\n'
        f'\t\t(property "Sheetfile" {S.q(rel)}\n\t\t\t(at {S.fmt(x)} {S.fmt(round(y + h + 0.5846, 4))} 0)\n'
        f'\t\t\t{_eff(justify="left top")}\n\t\t)\n'
        f'\t\t(instances\n\t\t\t(project {S.q(project)}\n{inst}\n\t\t\t)\n\t\t)\n\t)')
    text = _insert_top(parent.read_text(encoding="utf-8"), block)
    parent.write_text(text, encoding="utf-8")
    fixed = fix_instances(root)
    return {"sheet": name, "file": str(child), "created_file": created, "page": page,
            "at": [x, y], "size": [w, h], "instances_updated": fixed}


@mcp.tool()
def add_sheet_pin(schematic_path: str, sheet: str, name: str, shape: str = "bidirectional", side: str = "left",
                  offset_mm: float | None = None, child_pin: str | None = None) -> dict:
    """Add a pin to a sub-sheet's box in the parent (schematic_path = the parent file) and the matching
    hierarchical label inside the sub-sheet. shape: input, output, bidirectional, tri_state, passive.
    side: left/right; offset_mm from the top of the box (default: next free 2.54 mm slot).
    child_pin 'U1.5' wires the label to that pin inside the sub-sheet; otherwise the label is placed at
    the sub-sheet's left margin and you can later use label_pin(kind='hierarchical', net=name).
    In the parent, connect to the pin with '<sheet>.<pin name>', e.g. connect_pins('U1.3', 'Power.VOUT')."""
    if shape not in _SHEET_SHAPES:
        raise ValueError(f"shape must be one of {_SHEET_SHAPES}")
    if side not in ("left", "right"):
        raise ValueError("side must be left or right")
    parent = Path(schematic_path).resolve()
    check_not_open(parent)
    text = parent.read_text(encoding="utf-8")
    blk = next((b for b in sheet_blocks(text) if b["name"] == sheet), None)
    if blk is None:
        raise KeyError(f"No sheet {sheet!r} in {parent.name}; sheets: {[b['name'] for b in sheet_blocks(text)]}")
    if any(p["name"] == name for p in blk["pins"]):
        raise ValueError(f"Sheet {sheet} already has a pin {name!r}")
    x = blk["x_mm"] if side == "left" else round(blk["x_mm"] + blk["w_mm"], 4)
    if offset_mm is None:
        taken = {round(p["y_mm"] - blk["y_mm"], 2) for p in blk["pins"] if p["x_mm"] == x}
        off = 2.54
        while round(off, 2) in taken:
            off += 2.54
        if off >= blk["h_mm"]:
            raise ValueError(f"Sheet {sheet} is full on the {side}; make it taller or pass offset_mm")
    else:
        off = round(offset_mm / 1.27) * 1.27
    y = round(blk["y_mm"] + off, 4)
    child = (parent.parent / blk["file"]).resolve()
    existing = re.search(r'\(hierarchical_label ' + re.escape(S.q(name)) + r'\s', child.read_text(encoding="utf-8"))
    if existing and child_pin:  # a shared sheet (another copy) already has this port: reuse it if it's on that pin
        at = _hlabel_pin(child, name)
        if child_pin not in at:
            raise ValueError(f"{blk['file']} already has port {name!r} on {', '.join(at) or 'no pin'}; "
                             f"every copy of a sheet shares it, so it can't also go on {child_pin}")
    angle = 180 if side == "left" else 0
    just = "left" if side == "left" else "right"
    pin = (f'(pin {S.q(name)} {shape}\n\t\t\t(at {S.fmt(x)} {S.fmt(y)} {angle})\n\t\t\t(uuid "{_uuid()}")\n'
           f'\t\t\t{_eff(justify=just)}\n\t\t)')
    s, e = blk["span"]
    i = text.rfind("(instances", s, e)
    i = text.rfind("\n", s, i) + 1
    text = text[:i] + "\t\t" + pin + "\n" + text[i:]
    parent.write_text(text, encoding="utf-8")

    from . import schematic as sc
    if existing:  # the sub-sheet already has this port (e.g. another copy of the same sheet)
        return {"sheet": sheet, "pin": f"{sheet}.{name}", "at": [x, y], "child_label_at": "existing"}
    if child_pin:
        sc.label_pin(str(child), child_pin, name, kind="hierarchical")
        _set_last_hlabel_shape(child, name, shape)
        where = child_pin
    else:
        n = len(re.findall(r"\(hierarchical_label ", child.read_text(encoding="utf-8")))
        lx, ly = 25.4, 25.4 + 5.08 * n
        sc.add_label(str(child), name, lx, ly, rotation_deg=180, kind="hierarchical")
        _set_last_hlabel_shape(child, name, shape)
        where = [lx, ly]
    return {"sheet": sheet, "pin": f"{sheet}.{name}", "at": [x, y], "child_label_at": where}


def _hlabel_pin(child: Path, name: str) -> list[str]:
    """Pins ('R1.2') the sub-sheet's hierarchical label `name` is connected to."""
    from .sch_router import _Model
    from .schematic import Sch
    m = _Model(Sch(str(child)))
    comps = {m.comp(("C", cell)) for kind, text, cell in m._labels if kind == "H" and text == name}
    return sorted(p for p, info in m.pins.items() if m.comp(info["node"]) in comps)


def _set_last_hlabel_shape(child: Path, name: str, shape: str):
    t = child.read_text(encoding="utf-8")
    ms = list(re.finditer(r'\(hierarchical_label ' + re.escape(S.q(name)) + r'\s*\(shape \w+\)', t))
    if ms:
        m = ms[-1]
        t = t[:m.start()] + f"(hierarchical_label {S.q(name)}\n\t\t(shape {shape})" + t[m.end():]
        child.write_text(t, encoding="utf-8")


def sheet_pin_xy(schematic_path, pin_ref: str) -> dict | None:
    """'<sheet>.<pin>' -> {'pin','x_mm','y_mm','outward'} for a sheet pin in this file, else None."""
    if "." not in pin_ref:
        return None
    sheet, name = pin_ref.split(".", 1)
    for b in sheet_blocks(Path(schematic_path).read_text(encoding="utf-8")):
        if b["name"] == sheet:
            for p in b["pins"]:
                if p["name"] == name:
                    out = [-1, 0] if p["angle"] == 180 else [1, 0]
                    return {"pin": pin_ref, "name": name, "type": p["shape"], "x_mm": p["x_mm"],
                            "y_mm": p["y_mm"], "outward": out}
            raise KeyError(f"Sheet {sheet} has no pin {name!r}; pins: {[p['name'] for p in b['pins']]}")
    return None


@mcp.tool()
def list_sheets(schematic_path: str) -> list[dict]:
    """The project's sheet hierarchy (from the root, whichever sheet you pass): name, file, instance
    path, depth, page, and for each sub-sheet its pins."""
    root = project_root(schematic_path)
    out = []
    for n in tree(root):
        d = {"name": n["name"], "file": str(n["file"]), "path": n["path"], "depth": n["depth"],
             "exists": n["file"].exists()}
        if n["file"].exists():
            d["sheets"] = [{"name": b["name"], "file": b["file"], "pins": [f"{p['name']} ({p['shape']})" for p in b["pins"]]}
                           for b in sheet_blocks(n["file"].read_text(encoding="utf-8"))]
        out.append(d)
    return out


@mcp.tool()
def remove_sheet(schematic_path: str, sheet: str, delete_file: bool = False) -> dict:
    """Remove a sub-sheet box from the parent. delete_file also deletes its .kicad_sch when no other
    sheet still uses it."""
    parent = Path(schematic_path).resolve()
    check_not_open(parent)
    text = parent.read_text(encoding="utf-8")
    blk = next((b for b in sheet_blocks(text) if b["name"] == sheet), None)
    if blk is None:
        raise KeyError(f"No sheet {sheet!r} in {parent.name}")
    s, e = blk["span"]
    ls = text.rfind("\n", 0, s) + 1
    parent.write_text(text[:ls] + text[e:].lstrip(" \t").removeprefix("\n"), encoding="utf-8")
    child = (parent.parent / blk["file"]).resolve()
    deleted = False
    if delete_file and child.exists() and child not in {n["file"] for n in tree(start=parent)}:
        child.unlink()
        deleted = True
    fix_instances(parent)
    return {"removed": sheet, "file_deleted": deleted}

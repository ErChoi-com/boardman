"""Schematic checks and housekeeping, after the feature lists of mixelpixx/KiCAD-MCP-Server and
copper-kicad-mcp (MIT): lint, annotate, text notes, title block, paper size. Written fresh here."""
from __future__ import annotations

import math
import re
from collections import defaultdict
from pathlib import Path

from . import hierarchy as H
from ..kicad import sexpr as S
from ..kicad.files import write_text
from ..answer import first
from ..app import check_not_open, mcp
from .schematic import Sch, _pin_positions, _prop, _sym_summary, _uuid

GRID = 1.27
_PAPERS = {"A5", "A4", "A3", "A2", "A1", "A0", "A", "B", "C", "D", "E", "USLetter", "USLegal", "USLedger"}


def _k(x, y):
    return (round(float(x), 2), round(float(y), 2))


def _on_segment(p, a, b, tol=0.01) -> bool:
    (px, py), (ax, ay), (bx, by) = p, a, b
    if abs((bx - ax) * (py - ay) - (by - ay) * (px - ax)) > tol * max(1.0, math.hypot(bx - ax, by - ay)):
        return False
    return min(ax, bx) - tol <= px <= max(ax, bx) + tol and min(ay, by) - tol <= py <= max(ay, by) + tol


def _off_grid(v: float) -> bool:
    """One grid predicate for the project: check_drawing's (it checks pin ends; lint checks symbol
    origins and wire ends, so the checks differ but agree on what 'on grid' means)."""
    from .sch_drawing_check import _on_grid
    return not _on_grid(v)


def _lint_file(f: Path, issues: list, label_count: dict, hlabels: dict):
    sch = Sch(str(f))
    tree = sch.tree
    name = f.name
    wires = []
    for w in S.find(tree, "wire"):
        pts = [(float(xy[1]), float(xy[2])) for xy in S.find(S.first(w, "pts"), "xy")]
        if len(pts) == 2:
            wires.append(pts)
    pins = {}
    for _, _, t in sch.placed():
        info = _sym_summary(t)
        ref = info["ref"] or "?"
        try:
            for p in _pin_positions(sch, t):
                pins[_k(p["x_mm"], p["y_mm"])] = p["pin"]
        except KeyError:
            issues.append({"sheet": name, "kind": "missing_lib_symbol", "ref": ref, "severity": "error"})
        if ref.endswith("?"):
            issues.append({"sheet": name, "kind": "unannotated", "ref": ref, "severity": "error",
                           "fix": "annotate_schematic"})
        if ref.startswith("#"):
            continue
        on_board = S.first(t, "on_board")
        if not (info["footprint"] or "").strip() and not (on_board and on_board[1] == "no"):
            issues.append({"sheet": name, "kind": "no_footprint", "ref": ref, "severity": "warning",
                           "fix": f"set_symbol_field {ref} Footprint <Lib:Name> (search_footprints)"})
        if not (info["value"] or "").strip() or info["value"] == "~":
            issues.append({"sheet": name, "kind": "no_value", "ref": ref, "severity": "warning"})
        if _off_grid(info["x_mm"]) or _off_grid(info["y_mm"]):
            issues.append({"sheet": name, "kind": "symbol_off_grid", "ref": ref, "at": [info["x_mm"], info["y_mm"]],
                           "severity": "warning", "fix": "move_schematic_symbol onto the 1.27 mm grid"})
    labels = []
    for kind in ("label", "global_label", "hierarchical_label"):
        for l in S.find(tree, kind):
            at = S.first(l, "at")
            labels.append((kind, l[1], (float(at[1]), float(at[2]))))
            if kind == "label":
                label_count[("local", name, l[1])] += 1
            elif kind == "global_label":
                label_count[("global", "", l[1])] += 1
            else:
                hlabels[f.resolve()].add(l[1])
    pt_of = lambda h: {_k(S.first(j, "at")[1], S.first(j, "at")[2]) for j in S.find(tree, h)}
    junctions, ncs = pt_of("junction"), pt_of("no_connect")
    sheet_pins = {}
    for b in H.sheet_blocks(sch.text):
        for p in b["pins"]:
            sheet_pins[_k(p["x_mm"], p["y_mm"])] = f"{b['name']}.{p['name']}"
    entries = set()
    for e in S.find(tree, "bus_entry"):
        at, sz = S.first(e, "at"), S.first(e, "size")
        x, y = float(at[1]), float(at[2])
        entries |= {_k(x, y), _k(x + float(sz[1]), y + float(sz[2]))}
    buses = []  # bus segments: a label on a bus names the bus
    for w in S.find(tree, "bus"):
        bp = [(float(xy[1]), float(xy[2])) for xy in S.find(S.first(w, "pts"), "xy")]
        buses += list(zip(bp, bp[1:]))
    label_pts = {_k(*p) for _, _, p in labels}
    anchors = set(pins) | junctions | ncs | set(sheet_pins) | entries | label_pts
    ends = defaultdict(int)
    for a, b in wires:
        ends[_k(*a)] += 1
        ends[_k(*b)] += 1
    for i, (a, b) in enumerate(wires):
        for p in (a, b):
            kp = _k(*p)
            if _off_grid(p[0]) or _off_grid(p[1]):
                issues.append({"sheet": name, "kind": "wire_off_grid", "at": list(p), "severity": "warning"})
            if kp in anchors or ends[kp] > 1:
                continue
            if any(_on_segment(p, c, d) for j, (c, d) in enumerate(wires) if j != i):
                continue
            issues.append({"sheet": name, "kind": "dangling_wire_end", "at": list(p), "severity": "warning",
                           "fix": "extend the wire to a pin, or delete it"})
        if a == b:
            issues.append({"sheet": name, "kind": "zero_length_wire", "at": list(a), "severity": "warning"})
    for kind, text, p in labels:
        kp = _k(*p)
        if kp in pins or kp in sheet_pins or any(_on_segment(p, c, d) for c, d in wires + buses):
            continue
        issues.append({"sheet": name, "kind": "floating_label", "label": text, "label_kind": kind, "at": list(p),
                       "severity": "error", "fix": "a label must sit on a wire end or a pin (label_pin does this)"})
    for kp, pin in pins.items():
        if kp in ncs and (kp in label_pts or ends.get(kp)):
            issues.append({"sheet": name, "kind": "no_connect_on_connected_pin", "pin": pin, "severity": "warning"})
    return [(b, f) for b in H.sheet_blocks(sch.text)]


@mcp.tool()
def lint_schematic(schematic_path: str) -> dict:
    """Static checks over the whole sheet hierarchy, complementing run_erc: unannotated or duplicate
    references, symbols without a footprint or value, dangling wire ends, floating labels, labels
    used only once (likely typos), sheet pins with no matching hierarchical label (and the reverse),
    off-grid symbols and wires, zero-length wires. Each issue carries a suggested fix."""
    root = H.project_root(schematic_path)
    nodes = H.tree(root) if root.exists() else [{"file": Path(schematic_path).resolve(), "path": "/"}]
    issues: list[dict] = []
    label_count: dict = defaultdict(int)
    hlabels: dict = defaultdict(set)
    seen, parent_blocks = set(), []
    for n in nodes:
        f = Path(n["file"])
        if f in seen or not f.exists():
            if not f.exists():
                issues.append({"sheet": f.name, "kind": "missing_sheet_file", "severity": "error"})
            continue
        seen.add(f)
        parent_blocks += _lint_file(f, issues, label_count, hlabels)
    for (scope, sheet, text), n in label_count.items():
        if n == 1:
            issues.append({"sheet": sheet or "(all)", "kind": f"single_{scope}_label", "label": text,
                           "severity": "warning", "fix": "a net label used once connects nothing; check the spelling"})
    for b, parent in parent_blocks:
        child = (parent.parent / b["file"]).resolve()
        have = hlabels.get(child, set())
        pins = {p["name"] for p in b["pins"]}
        for p in sorted(pins - have):
            issues.append({"sheet": parent.name, "kind": "sheet_pin_without_label", "sheet_name": b["name"],
                           "pin": p, "severity": "error"})
        for l in sorted(have - pins):
            issues.append({"sheet": child.name, "kind": "label_without_sheet_pin", "sheet_name": b["name"],
                           "label": l, "severity": "warning", "fix": f"add_sheet_pin {b['name']} {l}"})
    # the units of one multi-unit part (LM393 A, B and power) share a reference by design: a duplicate
    # is the same unit placed twice in one sheet instance, or one reference on two different parts
    refs = defaultdict(set)
    units = defaultdict(lambda: defaultdict(set))
    libs = defaultdict(set)
    for f in seen:
        text = f.read_text(encoding="utf-8")
        for s, e in S.top_level_blocks(text, "symbol"):
            t = S.parse(text[s:e])
            uid = S.first(t, "uuid")
            lib = S.first(t, "lib_id")
            for p in S.walk(t, "path"):
                r = S.first(p, "reference")
                if r and not str(r[1]).startswith("#"):
                    u = S.first(p, "unit") or S.first(t, "unit")
                    who = (uid[1] if uid else s, p[1])
                    refs[r[1]].add(who)
                    units[r[1]][(p[1], u[1] if u else 1)].add(who)
                    libs[r[1]].add(lib[1] if lib else None)
    for r, users in sorted(refs.items()):
        same_unit_twice = any(len(w) > 1 for w in units[r].values())
        if len(users) > 1 and not r.endswith("?") and (same_unit_twice or len(libs[r]) > 1):
            issues.append({"kind": "duplicate_reference", "ref": r, "count": len(users), "severity": "error",
                           "fix": "annotate_schematic reset=True, or set_symbol_field Reference"})
    errors = sum(i["severity"] == "error" for i in issues)
    return {"sheets": len(seen), "errors": errors, "warnings": len(issues) - errors, 
            "issues": first(sorted(issues, key=lambda i: i["severity"] != "error"), 200)}


# ----------------------------------------------------------------------------- annotate
def _prefix(ref: str) -> str:
    return re.sub(r"[\d?]+$", "", ref)


@mcp.tool()
def annotate_schematic(schematic_path: str, reset: bool = False, order: str = "x") -> dict:
    """Number references across the whole project: every 'R?' becomes the next free 'R<n>'. With
    reset=True all references are renumbered from 1 per prefix (power symbols '#...' untouched).
    order: 'x' (left to right, then top to bottom; KiCad's default) or 'y' (top to bottom first).
    Sheets are visited in hierarchy order. Sync the PCB afterwards."""
    if order not in ("x", "y"):
        raise ValueError("order must be 'x' or 'y'")
    root = H.project_root(schematic_path)
    nodes = H.tree(root) if root.exists() else [{"file": Path(schematic_path).resolve()}]
    files = []
    for n in nodes:
        if Path(n["file"]).exists() and Path(n["file"]) not in files:
            files.append(Path(n["file"]))
    for f in files:
        check_not_open(f)
    texts = {f: f.read_text(encoding="utf-8") for f in files}
    todo, used = [], defaultdict(set)
    for fi, f in enumerate(files):
        text = texts[f]
        for s, e in S.top_level_blocks(text, "symbol"):
            t = S.parse(text[s:e])
            ref = _prop(t, "Reference") or "?"
            if ref.startswith("#"):
                continue
            inst_refs = {S.first(p, "reference")[1] for p in S.walk(t, "path") if S.first(p, "reference")}
            if reset or ref.endswith("?"):
                at = S.first(t, "at")
                x, y = float(at[1]), float(at[2])
                todo.append((fi, (x, y) if order == "x" else (y, x), f, s, e, _prefix(ref)))
            else:
                for r in inst_refs | {ref}:
                    m = re.fullmatch(r"(.*?)(\d+)", r)
                    if m:
                        used[m.group(1)].add(int(m.group(2)))
    todo.sort(key=lambda r: (r[0], r[1]))
    changes, edits = [], defaultdict(list)
    for fi, _, f, s, e, prefix in todo:
        n = 1
        while n in used[prefix]:
            n += 1
        used[prefix].add(n)
        new = f"{prefix}{n}"
        block = texts[f][s:e]
        old = _prop(S.parse(block), "Reference")
        block = re.sub(r'(\(property "Reference" )"[^"]*"', lambda m: m.group(1) + S.q(new), block, count=1)
        block = re.sub(r'(\(reference )"[^"]*"', lambda m: m.group(1) + S.q(new), block)
        edits[f].append((s, e, block))
        changes.append({"sheet": f.name, "from": old, "to": new})
    for f, lst in edits.items():
        text = texts[f]
        for s, e, block in sorted(lst, reverse=True):
            text = text[:s] + block + text[e:]
        write_text(f, text)
    multi = len({n["file"] for n in nodes}) < len(nodes)
    if multi and edits:
        H.fix_instances(root)
    return {"renamed": len(changes), "changes": changes,
            "note": "Run sync_pcb_from_schematic so the board follows." if changes else "Nothing to annotate."}


# ----------------------------------------------------------------------------- text, title block, paper
@mcp.tool()
def add_schematic_text(schematic_path: str, text: str, x_mm: float, y_mm: float, size_mm: float = 1.27,
                       rotation_deg: float = 0, bold: bool = False) -> str:
    """Put a free text note on the schematic (design notes, revision remarks, section headings)."""
    if not text:
        raise ValueError("text is empty")
    sch = Sch(schematic_path)
    bold_s = " (bold yes)" if bold else ""
    sch.insert(f'(text {S.q(text)}\n\t\t(exclude_from_sim no)\n\t\t(at {S.fmt(x_mm)} {S.fmt(y_mm)} {S.fmt(rotation_deg)})\n'
               f'\t\t(effects (font (size {S.fmt(size_mm)} {S.fmt(size_mm)}){bold_s}) (justify left bottom))\n'
               f'\t\t(uuid "{_uuid()}")\n\t)')
    sch.save()
    return f"Added text at ({x_mm}, {y_mm})"


@mcp.tool()
def set_title_block(schematic_path: str, title: str | None = None, date: str | None = None, rev: str | None = None,
                    company: str | None = None, comments: list[str] | None = None) -> dict:
    """Fill the drawing's title block (fields left as None keep their current value; comments are
    lines 1-9)."""
    sch = Sch(schematic_path)
    cur = S.first(sch.tree, "title_block") or []
    val = {k: (S.first(cur, k)[1] if S.first(cur, k) else None) for k in ("title", "date", "rev", "company")}
    old_comments = {int(c[1]): c[2] for c in S.find(cur, "comment")}
    for k, v in (("title", title), ("date", date), ("rev", rev), ("company", company)):
        if v is not None:
            val[k] = v
    if comments is not None:
        old_comments = {i + 1: c for i, c in enumerate(comments[:9])}
    lines = [f"\t\t({k} {S.q(v)})" for k, v in val.items() if v]
    lines += [f"\t\t(comment {i} {S.q(c)})" for i, c in sorted(old_comments.items()) if c]
    block = "(title_block\n" + "\n".join(lines) + "\n\t)"
    starts = list(S.top_level_blocks(sch.text, "title_block"))
    if starts:
        s, e = starts[0]
        sch.text = sch.text[:s] + block + sch.text[e:]
    else:
        m = re.search(r"\(paper [^)]*\)", sch.text)
        if not m:
            raise ValueError("Schematic has no (paper ...) entry")
        sch.text = sch.text[:m.end()] + "\n\t" + block + sch.text[m.end():]
    sch.save()
    return {**{k: v for k, v in val.items() if v}, "comments": [c for _, c in sorted(old_comments.items())]}


@mcp.tool()
def set_paper(schematic_path: str, size: str = "A4", portrait: bool = False) -> str:
    """Set the sheet size: A5..A0, A..E, USLetter, USLegal, USLedger; portrait=True turns it upright."""
    if size not in _PAPERS:
        raise ValueError(f"size must be one of {sorted(_PAPERS)}")
    sch = Sch(schematic_path)
    new = f'(paper "{size}"{" portrait" if portrait else ""})'
    sch.text, n = re.subn(r'\(paper "[^"]*"(?: portrait)?\)', lambda m: new, sch.text, count=1)
    if not n:
        raise ValueError("Schematic has no (paper ...) entry")
    sch.save()
    return f"Paper {size}{' portrait' if portrait else ''}"

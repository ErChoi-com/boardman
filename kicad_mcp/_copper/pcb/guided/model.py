"""What a KiCad board's own files say that the core's board (core/board.py) has to know: custom design rules, footprints' own clearances, which
nets are named as a pair."""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..core import board as _board


_TOK = re.compile(r'"(?:\\.|[^"\\])*"|[()]')
_NUM = re.compile(r"\s+(-?[\d.]+)")
_STR = re.compile(r'\s+"((?:\\.|[^"\\])*)"')


def local_overrides_from_file(pcb_path) -> dict:
    """What the worker's extract does not carry, read from the .kicad_pcb text (stdlib only):

        {'mask_margin': mm, 'mask_web': mm,                      board setup (0.0 when absent)
         'mask_gap': mm,                                         what else the project keeps between a mask opening and other nets' copper
         'fp_clearance': {ref: mm}, 'pad_clearance': {(ref, pad number): mm},
         'fp_mask_margin': {ref: mm}, 'pad_mask_margin': {(ref, pad number): mm}}

    KiCad resolves a pad's clearance override as pad value, else footprint value (the extract only has the
    pad's own); the solder-mask margin as pad, else footprint, else board. Hand the dict to ``Oracle(overrides=)``."""
    out = {"mask_margin": 0.0, "mask_web": 0.0, "mask_gap": 0.0, "fp_clearance": {}, "pad_clearance": {}, "fp_mask_margin": {},
           "pad_mask_margin": {}}
    try:
        with open(pcb_path, encoding="utf-8", errors="replace") as f:
            txt = f.read()
    except OSError:
        return out
    try:
        rules = json.loads(Path(pcb_path).with_suffix(".kicad_pro").read_text(encoding="utf-8"))["board"]["design_settings"]["rules"]
        out["mask_gap"] = max(float(rules.get("solder_mask_to_copper_clearance") or 0.0), 0.0)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass                                # no project beside it, or one of another make: KiCad's own 0

    def num(pos):
        m = _NUM.match(txt, pos)
        return float(m.group(1)) if m else None

    depth = 0
    fp = pad = None           # open footprint: [ref, clearance, mask, [[pad number, clearance, mask], ...]]
    for m in _TOK.finditer(txt):
        t = m.group()
        if t == "(":
            depth += 1
            e = m.end()
            if depth == 2:
                if txt.startswith("footprint", e):
                    fp = [None, None, None, []]
            elif depth == 3:
                if fp is not None:
                    if txt.startswith("pad ", e):
                        sm = _STR.match(txt, e + 3)
                        pad = [sm.group(1) if sm else "", None, None]
                    elif txt.startswith("clearance", e):
                        fp[1] = num(e + 9)
                    elif txt.startswith("solder_mask_margin", e):
                        fp[2] = num(e + 18)
                    elif txt.startswith('property "Reference"', e):
                        sm = _STR.match(txt, e + 20)
                        fp[0] = sm.group(1) if sm else fp[0]
                    elif txt.startswith("fp_text reference", e):
                        sm = _STR.match(txt, e + 17)
                        fp[0] = sm.group(1) if sm else fp[0]
                elif txt.startswith("pad_to_mask_clearance", e):
                    out["mask_margin"] = num(e + 21) or 0.0
                elif txt.startswith("solder_mask_min_width", e):
                    out["mask_web"] = num(e + 21) or 0.0
            elif depth == 4 and pad is not None:
                if txt.startswith("clearance", e):
                    pad[1] = num(e + 9)
                elif txt.startswith("solder_mask_margin", e):
                    pad[2] = num(e + 18)
        elif t == ")":
            if depth == 3 and pad is not None:
                fp[3].append(pad)
                pad = None
            elif depth == 2 and fp is not None:
                ref = fp[0] or ""
                if fp[1]:
                    out["fp_clearance"][ref] = fp[1]
                if fp[2] is not None:
                    out["fp_mask_margin"][ref] = fp[2]
                for pn, c, mg in fp[3]:
                    if c:
                        out["pad_clearance"][(ref, pn)] = c
                    if mg is not None:
                        out["pad_mask_margin"][(ref, pn)] = mg
                fp = None
            depth -= 1
    return out


def dp_complement(name: str) -> str | None:
    """KiCad's DRC_ENGINE::MatchDpSuffix: the name of the other half of a differential pair, or None.
    Trailing digits and underscores are skipped; the first other character from the end must be + - P or N."""
    i = len(name) - 1
    while i >= 0:
        ch = name[i]
        if ch in "0123456789_":
            i -= 1
            continue
        swap = {"+": "-", "-": "+", "P": "N", "N": "P"}.get(ch)
        if swap is None:
            return None
        return name[:i] + swap + name[i + 1:]
    return None


_DRU_RULE = re.compile(r"\(rule\s+(\"[^\"]*\"|\S+)(.*?)(?=\(rule\s|\Z)", re.S)
_DRU_CONSTRAINT = re.compile(r"\(constraint\s+(\w+)\s*\(min\s+([-\d.]+)\s*(mm|mil|in)?\)")


# a condition that says by name which nets a rule is for, and nothing else
_NAMES_NETS = re.compile(r"\s*A\.(?:NetName|NetClass)\s*==\s*'[^']*'(?:\s*\|\|\s*A\.(?:NetName|NetClass)\s*==\s*'[^']*')*\s*")


def dru_minimums(path: Path) -> dict:
    """Conservative read of a .kicad_dru: the largest ``(min …)`` of the constraints the router
    cares about. Conditions are ignored on purpose (obeying a rule everywhere is always legal),
    except ``hole_size`` which only matters for vias, and the width of nets a rule names (a differential
    pair's): constraints.py lays those at the rule's ``opt``, and as a minimum for the whole board the widest
    pair would make every signal as wide as itself and refuse a thinner pair."""
    out = {}
    try:
        txt = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    txt = "\n".join(l for l in txt.splitlines() if not l.lstrip().startswith("#"))
    unit = {"mm": 1.0, None: 1.0, "mil": 0.0254, "in": 25.4}
    for m in _DRU_RULE.finditer(txt):
        body = m.group(2)
        cond = re.search(r"\(condition\s+\"([^\"]*)\"", body)
        named = bool(cond and _NAMES_NETS.fullmatch(cond.group(1)))
        cond = cond.group(1).lower() if cond else ""
        if "(layer" in body and "cu" not in body.lower():
            continue
        for c in _DRU_CONSTRAINT.finditer(body):
            name, val = c.group(1), float(c.group(2)) * unit.get(c.group(3), 1.0)
            if name in ("hole_size", "via_diameter", "annular_width") and cond and "via" not in cond:
                continue
            if name == "track_width" and named and re.match(r"\s*\(opt\s", body[c.end():]):
                continue
            if name in ("clearance", "edge_clearance", "hole_clearance", "hole_to_hole", "track_width",
                        "via_diameter", "hole_size", "annular_width"):
                out[name] = max(out.get(name, 0.0), val)
    return out


class Board(_board.Board):
    partner = staticmethod(dp_complement)       # KiCad pairs nets by their names

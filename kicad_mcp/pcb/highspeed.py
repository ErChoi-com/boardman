"""High-speed helpers around the built-in router: net length / skew / coupling report and KiCad
length, skew and diff-pair rules. The routing itself (coupled differential pairs, serpentine length
tuning, buses) is copper-kicad-mcp's v2 engine (vendored in _copper, MIT), driven by route_board's
plan: {"diff_pairs":[{"p","n","gap","width","skew"}], "groups":[{"nets":[..],"tol":..}], "buses":[..]}.
Pairs named like USB_D+/USB_D- or LVDS_P/LVDS_N are found by name without a plan (KiCad's rule)."""
from __future__ import annotations

import math

import pcbnew

from .._copper.pcb.v2.constraints import coupled_stats
from .._copper.pcb.guided.model import dp_complement
from ..answer import near
from ..app import load, mcp, mm
from .rules import nets_not_on_board, set_custom_rules


def _copper_of(b) -> dict:
    """net -> {'segs': [(layer, x1, y1, x2, y2, w)], 'arc_mm': float, 'vias': int}"""
    out: dict = {}
    for t in b.GetTracks():
        d = out.setdefault(t.GetNetname(), {"segs": [], "arc_mm": 0.0, "vias": 0})
        if isinstance(t, pcbnew.PCB_VIA):
            d["vias"] += 1
        elif isinstance(t, pcbnew.PCB_ARC):
            d["arc_mm"] += mm(int(t.GetLength()))
        else:
            s, e = t.GetStart(), t.GetEnd()
            d["segs"].append((t.GetLayer(), mm(s.x), mm(s.y), mm(e.x), mm(e.y), mm(t.GetWidth())))
    return out


@mcp.tool()
def net_lengths(board_path: str, nets: list[str] | None = None, pairs: bool = True) -> dict:
    """Routed length of nets (track + arc copper, mm) with via counts; for differential pairs (found by
    name: X+/X-, X_P/X_N, or both halves listed) the skew and how much of each runs coupled at its gap.
    nets: names to report (default: every routed net). Use it to check length matching after routing,
    or to pick a target length for a length group. A net with no copper is 0 mm; a name that is not a net of the
    board is an error."""
    b = load(board_path)
    cu = _copper_of(b)
    names = nets or sorted(n for n in cu if n)
    known = sorted(str(n) for n in b.GetNetsByName().asdict() if str(n))
    if gone := [n for n in names if n not in cu and n not in known]:
        like = near(known, gone[0])
        raise KeyError(f"No net {', '.join(map(repr, gone))} on this board; nets: {like}")
    rows = {}
    for n in names:
        d = cu.get(n, {"segs": [], "arc_mm": 0.0, "vias": 0})
        L = sum(math.hypot(x2 - x1, y2 - y1) for _, x1, y1, x2, y2, _ in d["segs"]) + d["arc_mm"]
        rows[n] = {"length_mm": round(L, 3), "vias": d["vias"], "segments": len(d["segs"])}
    out = {"nets": rows}
    if pairs:
        seen, prs = set(), []
        for n in names:
            m = dp_complement(n)
            if not m or n in seen or m not in cu or (m not in rows and nets):
                continue
            p, q = (n, m) if n.endswith(("+", "P")) or n.rstrip("0123456789_").endswith(("+", "P")) else (m, n)
            seen |= {p, q}
            lp = rows.get(p, {}).get("length_mm") or round(sum(math.hypot(s[3] - s[1], s[4] - s[2]) for s in cu[p]["segs"]), 3)
            lq = rows.get(q, {}).get("length_mm") or round(sum(math.hypot(s[3] - s[1], s[4] - s[2]) for s in cu[q]["segs"]), 3)
            sp, sq = cu[p]["segs"], cu[q]["segs"]
            w = (sp[0][5] if sp else 0.2)
            # the gap most of the pair's side-by-side length runs at, edge to edge (copper's coupling check
            # measures it; its coupled length is what runs within a tolerance of the gap it is given)
            gap = coupled_stats(sp, sq, w, 0.2)["gap_seen"]
            stats = {**coupled_stats(sp, sq, w, gap), "gap_mm": gap} if gap is not None else None
            if stats and stats["coupled_mm"][0] <= 0.5:
                stats = None
            prs.append({"p": p, "n": q, "skew_mm": round(abs(lp - lq), 3),
                        "coupled_mm": stats["coupled_mm"] if stats else [0, 0],
                        "gap_mm": stats["gap_mm"] if stats else None,
                        "coupled_pct": stats.get("coupled_pct") if stats else 0})
        out["pairs"] = prs
    return out


def _cond(nets: list[str]) -> str:
    for n in nets:
        if "'" in n or '"' in n:
            raise ValueError(f"Net name {n!r} can't contain quotes in a rule")
    return " || ".join(f"A.NetName == '{n}'" for n in nets)


@mcp.tool()
def add_length_rule(board_path: str, name: str, nets: list[str], min_mm: float | None = None,
                    max_mm: float | None = None, max_skew_mm: float | None = None,
                    diff_pair_gap_mm: float | None = None, max_uncoupled_mm: float | None = None) -> dict:
    """Add a KiCad custom rule for a set of nets: total length window (min/max), skew between them,
    and for pairs the gap and allowed uncoupled length. DRC reports violations, and route_board reads
    the same rules to couple pairs and tune lengths with serpentines (no plan needed). In a name * and ? stand for other
    letters (SD_DQ*: a whole bus). not_on_board lists the
    nets the board doesn't have: the rule does nothing for them."""
    if not name or not name.replace("_", "").replace("-", "").isalnum():
        raise ValueError("name: letters, digits, - and _ only")
    if not nets:
        raise ValueError("nets is empty")
    cons = []
    if min_mm is not None or max_mm is not None:
        rng = (f"(min {min_mm}mm)" if min_mm is not None else "") + (f" (max {max_mm}mm)" if max_mm is not None else "")
        cons.append(f"(constraint length {rng.strip()})")
    if max_skew_mm is not None:
        cons.append(f"(constraint skew (max {max_skew_mm}mm))")
    if diff_pair_gap_mm is not None:
        cons.append(f"(constraint diff_pair_gap (opt {diff_pair_gap_mm}mm))")
    if max_uncoupled_mm is not None:
        cons.append(f"(constraint diff_pair_uncoupled (max {max_uncoupled_mm}mm))")
    if not cons:
        raise ValueError("Give at least one of min_mm, max_mm, max_skew_mm, diff_pair_gap_mm, max_uncoupled_mm")
    for v in (min_mm, max_mm, max_skew_mm, diff_pair_gap_mm, max_uncoupled_mm):
        if v is not None and not (0 <= float(v) <= 1e5):
            raise ValueError("lengths must be between 0 and 100000 mm")
    rule = f'(rule "{name}"\n\t(condition "{_cond(nets)}")\n\t' + "\n\t".join(cons) + ")"
    path = set_custom_rules(board_path, rule, append=True)
    return {"rule": name, "file": path, "constraints": cons} | nets_not_on_board(load(board_path), nets, wild=True)

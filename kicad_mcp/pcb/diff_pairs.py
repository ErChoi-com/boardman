"""Differential pairs: define a pair once (net class with the pair's width and gap, plus a KiCad
custom rule for gap window, skew and uncoupled length) and check routed copper against it.

define_diff_pair writes what KiCad's own DRC and interactive diff-pair router read (net class
diff-pair width/gap; (constraint diff_pair_gap / skew / diff_pair_uncoupled / track_width) in the
.kicad_dru), and route_board's coupled-pair router reads the same rules. check_diff_pairs measures
the routed pair (length per half, skew, edge gap actually used, uncoupled length, widths) and says
which limit each pair breaks, without running DRC.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

from ..kicad import sexpr as S
from .._copper.pcb.v2.constraints import coupled_stats
from .._copper.pcb.guided.model import dp_complement
from ..app import load, mcp
from . import bounds as B
from .highspeed import _copper_of
from .rules import set_custom_rules, set_net_class

PREFIX = "diffpair_"
_NAME = re.compile(r"^[A-Za-z0-9_\-]{1,48}$")


def _num(v, what: str, lo: float, hi: float) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
        raise ValueError(f"{what} must be a number in [{lo}, {hi}], got {v!r}")
    return float(v)


def _pair_base(p: str) -> str:
    """'USB_D+' -> 'USB_D', '/LVDS_P0' -> 'LVDS_0': a rule/class-safe name for the pair."""
    i = len(p) - 1
    while i >= 0 and p[i] in "0123456789_":
        i -= 1
    base = (p[:i] + p[i + 1:]).strip("/")
    return re.sub(r"[^A-Za-z0-9_\-]", "_", base).strip("_") or "pair"


def _rule_spans(text: str) -> dict[str, tuple[int, int]]:
    out = {}
    for m in re.finditer(r'\(rule\s+"?([^"\s)]+)"?', text):
        out[m.group(1)] = (m.start(), S.block_end(text, m.start()))
    return out


def _dru(board_path: str) -> Path:
    return Path(board_path).with_suffix(".kicad_dru")


def _f(x: float) -> str:
    return f"{round(x, 4):g}"


@mcp.tool()
def define_diff_pair(board_path: str, p_net: str, n_net: str, width_mm: float, gap_mm: float,
                     max_skew_mm: float | None = None, max_uncoupled_mm: float | None = None,
                     gap_tolerance_mm: float = 0.02, net_class: str | None = None,
                     gap_max_mm: float | None = None) -> dict:
    """Define a differential pair: a net class (default 'DP_<base>') holding both nets with the
    pair's track width and diff-pair width/gap, and a custom rule 'diffpair_<base>' with the gap
    window (gap +- gap_tolerance_mm), the track width, max skew and max uncoupled length. KiCad's
    DRC and diff-pair router, and route_board, read both. Net names must form a KiCad pair
    (X+/X-, X_P/X_N, trailing digits allowed), or KiCad won't treat them as one. gap_max_mm: a wider upper
    end for the window. KiCad's DRC counts every stretch outside it as an error, also the last mm to a connector whose
    pads stand further apart; as the halves part, the impedance rises to twice that of one alone, no further, so where
    calc(impedance) allows that figure the halves may part as far as their pads do. Calling again
    for the same pair replaces its rule. Check routed copper with check_diff_pairs."""
    for v, w in ((p_net, "p_net"), (n_net, "n_net")):
        if not isinstance(v, str) or not v or len(v) > 200 or "'" in v or '"' in v or re.search(r"[\x00-\x1f]", v):
            raise ValueError(f"{w} must be a net name without quotes, got {v!r}")
    if dp_complement(p_net) != n_net:
        raise ValueError(f"{p_net!r} and {n_net!r} are not a KiCad differential pair: names must differ only in "
                         f"the last +/- or P/N (before trailing digits/underscores), e.g. USB_D+ / USB_D-")
    if p_net.rstrip("0123456789_")[-1:] in "-N":
        p_net, n_net = n_net, p_net
    w = _num(width_mm, "width_mm", 0.05, 5)
    g = _num(gap_mm, "gap_mm", 0.05, 5)
    tol = _num(gap_tolerance_mm, "gap_tolerance_mm", 0, g - 0.01)
    top = g + tol if gap_max_mm is None else _num(gap_max_mm, "gap_max_mm", g + tol, 100)
    skew = None if max_skew_mm is None else _num(max_skew_mm, "max_skew_mm", 0, 1e4)
    unc = None if max_uncoupled_mm is None else _num(max_uncoupled_mm, "max_uncoupled_mm", 0, 1e5)
    base = _pair_base(p_net)
    cls = net_class or f"DP_{base}"
    if not _NAME.match(cls):
        raise ValueError(f"net_class: letters, digits, - and _ only, got {cls!r}")
    board = load(board_path)
    nets = {str(n) for n in board.GetNetsByName().keys()}
    missing = [n for n in (p_net, n_net) if n not in nets]
    if missing:
        raise KeyError(f"No net {missing} on the board; create the nets first (assign_net or sync)")
    made = set_net_class(board_path, cls, track_width_mm=w, diff_pair_width_mm=w, diff_pair_gap_mm=g, nets=[p_net, n_net])
    name = PREFIX + base
    cons = [f"(constraint track_width (min {_f(w)}mm) (opt {_f(w)}mm))",
            f"(constraint diff_pair_gap (min {_f(g - tol)}mm) (opt {_f(g)}mm) (max {_f(top)}mm))"]
    if skew is not None:
        cons.append(f"(constraint skew (max {_f(skew)}mm))")
    if unc is not None:
        cons.append(f"(constraint diff_pair_uncoupled (max {_f(unc)}mm))")
    rule = (f'(rule "{name}"\n\t(condition "A.NetName == \'{p_net}\' || A.NetName == \'{n_net}\'")\n\t'
            + "\n\t".join(cons) + ")")
    dru = _dru(board_path)
    old = dru.read_text(encoding="utf-8") if dru.exists() else ""
    sp = _rule_spans(old).get(name)
    if sp:
        old = old[:sp[0]] + old[sp[1]:]
    body = "\n".join(l for l in old.splitlines() if l.strip() and not l.strip().startswith("(version"))
    path = set_custom_rules(board_path, (body + "\n" if body else "") + rule, append=False)
    return {"pair": [p_net, n_net], "net_class": cls, "rule": name, "file": path, "width_mm": w, "gap_mm": g,
            "gap_window_mm": [round(g - tol, 4), round(top, 4)], "max_skew_mm": skew,
            "max_uncoupled_mm": unc} | {k: v for k, v in made.items() if k == "other_class_first"}


def _read_pairs(board_path: str) -> list[dict]:
    dru = _dru(board_path)
    if not dru.exists():
        return []
    text = dru.read_text(encoding="utf-8")
    out = []
    for name, (s, e) in _rule_spans(text).items():
        if not name.startswith(PREFIX):
            continue
        blk = text[s:e]
        nets = re.findall(r"A\.NetName == '([^']*)'", blk)
        if len(nets) != 2:
            continue
        num = lambda pat: (lambda m: float(m.group(1)) if m else None)(re.search(pat, blk))
        out.append({"rule": name, "p": nets[0], "n": nets[1],
                    "width_mm": num(r"track_width \(min ([\d.]+)mm"),
                    "gap_mm": num(r"diff_pair_gap \(min [\d.]+mm\) \(opt ([\d.]+)mm"),
                    "gap_min_mm": num(r"diff_pair_gap \(min ([\d.]+)mm"),
                    "gap_max_mm": num(r"diff_pair_gap \(min [\d.]+mm\) \(opt [\d.]+mm\) \(max ([\d.]+)mm"),
                    "max_skew_mm": num(r"skew \(max ([\d.]+)mm"),
                    "max_uncoupled_mm": num(r"diff_pair_uncoupled \(max ([\d.]+)mm")})
    return out


B.SOURCES.append(lambda path: {"pairs": [(d["p"], d["n"]) for d in _read_pairs(path)]})     # the placer keeps them side by side


@mcp.tool()
def list_diff_pairs(board_path: str) -> list[dict]:
    """Differential pairs defined with define_diff_pair (read from the board's .kicad_dru): nets,
    width, gap window, max skew and max uncoupled length."""
    return _read_pairs(board_path)


@mcp.tool()
def check_diff_pairs(board_path: str, pairs: list[str] | None = None) -> dict:
    """Measure each defined pair's routed copper against its rule: length of each half, skew,
    the edge gap the halves mostly run at, coupled / uncoupled length, track widths. Each pair gets
    ok and problems (unrouted half, skew over max, gap outside the window, uncoupled over max,
    wrong width). pairs: rule names or P-net names to check (default: every defined pair). Use it
    after routing or length tuning; KiCad's DRC enforces the same rule."""
    defs = _read_pairs(board_path)
    if pairs is not None:
        if not isinstance(pairs, list) or not all(isinstance(x, str) for x in pairs):
            raise TypeError("pairs must be a list of rule or net names")
        want = set(pairs)
        unknown = want - {d["rule"] for d in defs} - {d["p"] for d in defs} - {d["n"] for d in defs}
        if unknown:
            raise KeyError(f"No differential pair {sorted(unknown)}; defined: {[d['rule'] for d in defs]}")
        defs = [d for d in defs if want & {d["rule"], d["p"], d["n"]}]
    cu = _copper_of(load(board_path))
    rows = []
    for d in defs:
        sp, sn = cu.get(d["p"], {"segs": [], "arc_mm": 0.0}), cu.get(d["n"], {"segs": [], "arc_mm": 0.0})
        lp = sum(math.hypot(s[3] - s[1], s[4] - s[2]) for s in sp["segs"]) + sp["arc_mm"]
        ln = sum(math.hypot(s[3] - s[1], s[4] - s[2]) for s in sn["segs"]) + sn["arc_mm"]
        row = {"rule": d["rule"], "p": d["p"], "n": d["n"], "length_mm": [round(lp, 3), round(ln, 3)],
               "skew_mm": round(abs(lp - ln), 3), "problems": []}
        probs = row["problems"]
        if not sp["segs"] and not sp["arc_mm"] or not sn["segs"] and not sn["arc_mm"]:
            probs.append(f"unrouted: {', '.join(n for n, c in ((d['p'], sp), (d['n'], sn)) if not c['segs'] and not c['arc_mm'])}")
            row["ok"] = False
            rows.append(row)
            continue
        w = d["width_mm"] or sp["segs"][0][5]
        st = coupled_stats(sp["segs"], sn["segs"], w, d["gap_mm"] or 0.2,
                           gap_lo=d["gap_min_mm"], gap_hi=d["gap_max_mm"], tol=1e-3)
        row |= {"gap_seen_mm": None if st.get("gap_seen") is None else round(st["gap_seen"], 4),
                "coupled_mm": [round(v, 3) for v in st["coupled_mm"]],
                "uncoupled_mm": [round(v, 3) for v in st["uncoupled_mm"]]}
        if d["max_skew_mm"] is not None and row["skew_mm"] > d["max_skew_mm"] + 1e-3:
            probs.append(f"skew {row['skew_mm']} mm > max {d['max_skew_mm']} mm")
        gs = row["gap_seen_mm"]
        if d["gap_min_mm"] is not None and (gs is None or not d["gap_min_mm"] - 1e-3 <= gs <= d["gap_max_mm"] + 1e-3):
            probs.append(f"gap {gs} mm outside {d['gap_min_mm']}..{d['gap_max_mm']} mm"
                         if gs is not None else "halves never run side by side")
        if d["max_uncoupled_mm"] is not None and max(row["uncoupled_mm"]) > d["max_uncoupled_mm"] + 1e-3:
            probs.append(f"uncoupled {max(row['uncoupled_mm'])} mm > max {d['max_uncoupled_mm']} mm")
        if d["width_mm"] is not None:
            bad = sorted({round(s[5], 4) for s in sp["segs"] + sn["segs"] if abs(s[5] - d["width_mm"]) > 1e-3})
            if bad:
                probs.append(f"track width {bad} mm, rule says {d['width_mm']} mm")
        row["ok"] = not probs
        rows.append(row)
    return {"pairs": rows, "ok": all(r["ok"] for r in rows), "checked": len(rows)}

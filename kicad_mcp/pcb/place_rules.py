"""The numbers auto_place goes by, as data: every rule with its default, its range and what it means.

A rule is changed for one run with auto_place(rules={...}) and for a project in kicad_mcp_layout.json (layout_rules). The inputs of
the formulas (bounds.INPUTS) are rules too. A new number goes here, not into the code that uses it."""
from __future__ import annotations

import math

from . import bounds as B
from .part_gaps import assemblers

# ── layout principles: limits and weights (auto_place `rules`) ───────────
# Defaults from the layout sections of switching-regulator datasheets (TI LMR33630 / LM25149,
# ADI AN-136: hot loop of minimum area, switch-node copper minimal), MCU oscillator guidance
# (Microchip, Arrow: crystal and load caps as close as possible to the oscillator pins) and
# decoupling practice (cap at the pin), plus zoning noisy power stages away from clocks.
# name: (default, kind, lowest, highest, what). kind: "mm" / "ratio" / "weight" / "count" (int) /
# "table" ([[fill_below, mm], ...]). A range written (lo, hi) is inclusive; LO_OPEN names exclude lo.
RULES = {
    # hard limits (placement never accepts a state that breaks one more; principles_report lists any left)
    "decap_max_mm": (3.0, "mm", 0, 100, "a decoupling cap's pad to the IC supply pin it serves, at most"),
    "side_change_mm": (1.6, "mm", 0, 50, "sides='both': a change of board side counts as this many mm of wiring"),
    "small_part_mm2": (6.0, "mm2", 0, 500, "sides='both': parts with a bigger courtyard than this, and power stages, are "
                                           "placed before the rest"),
    "crystal_max_mm": (5.0, "mm", 0, 100, "a crystal pad to the MCU oscillator pin, at most"),
    "xtal_cap_max_mm": (3.0, "mm", 0, 100, "a crystal load cap's pad to the crystal pad, at most"),
    "noise_clearance_mm": (10.0, "mm", 0, 500, "switcher inductors / catch diodes to the crystal and its load caps, "
                                               "at least (0 = off)"),
    "stage_ratio": (1.0, "ratio", 0, 20, "a power-stage part's pad to its regulator pin (Cin -> VIN, diode / inductor "
                                         "-> SW), at most this x the part's larger courtyard side"),
    "crowd_ratio": (1.3, "ratio", 1, 10, "bounds formula: a switch node's limit is never under this x the shortest tree over its pads if every two stood at "
                    "their least distance; more than two can't all do that at once"),
    "sw_ratio": (1.0, "ratio", 0, 20, "a switch node's wiring (MST over its pads) at most this x the inductor's larger "
                                      "courtyard side"),
    "loop_ratio": (2.0, "ratio", 0, 20, "a hot-loop perimeter (through the pads) at most this x (input cap's + catch "
                                        "diode's larger courtyard side + the VIN-to-SW pin distance)"),
    "fill_max_ratio": (0.85, "ratio", 0, 1, "fit: the top-side courtyards may take at most this share of the board"),
    "corner_zone_ratio": (0.12, "ratio", 0, 0.5, "fit: a locked part within this share of the board's smaller side "
                                                 "of two edges belongs to that corner and keeps its corner offset"),
    "decap_blocks": ("on", "choice", ["off", "on"], None, "a chip's decoupling capacitors as one block that is laid out exactly inside the search "
                     "(decaps.py), or each on its own"),
    "block_turns": (6, "count", 1, 10000, "how often each block is laid out again while the board is annealed"),
    "start": ("best", "choice", ["best", "grown", "settled", "here"], None, "what the search starts from: the layout as it stands (here: it is mended, not made anew), parts set down one by one round the "
              "main chip (grown), all pushed and pulled to rest at once (settled, settle.py), or both, and the better one is kept"),
    "settled_starts": (3, "count", 1, 12, "how many of the settled starts are laid out and annealed"),
    "trial_share": (0.25, "ratio", 0, 1, "how long each start is annealed to find the best one, as a share of the run that one then gets"),
    "schedule": ("geometric", "choice", ["geometric", "adaptive"], None, "annealing: how the temperature falls"),
    "settle": ("adaptive", "choice", ["fixed", "adaptive"], None, "how the push-and-pull step runs"),
    "settle_cross": (0.0, "weight", 0, 1000, "settle: what undoing a crossing of two nets' wires is worth, in mm of wiring (0 = not looked at there)"),
    "settle_room": (0.0, "ratio", 0, 20, "settle: a part takes this x a via and its clearance more room for each of its pins that is joined"),
    "settle_sides": ("half", "choice", ["half", "chosen"], None, "sides='both', settle: what may stand on either side pushes half as hard, or gets a side of its own there"),
    "below_weight": (0.0, "weight", 0, 1000, "sides='both': cost of a part on the bottom that could stand on top, in mm of wiring for each mm2 of its courtyard"),
    "set_down": ("size", "choice", ["roles", "size"], None, "how what came to rest is put on the grid"),
    "goal_weight": (2.0, "weight", 0, 1000, "cost per mm a part is set down from where it came to rest"),
    # room between parts: pad to pad or body to body, whichever is less (spacing.py)
    "bounds": ("formula", "choice", ["formula", "fixed"], None, "how near and how far parts may stand: worked out from the board and its "
               "parts (bounds.py), or the set figures alone (spacing_table, the *_gap_mm and the *_max_mm)"),
    "without": ([], "names", list(B.NAMES), None, "bounds of the formula left out: " + ", ".join(B.NAMES)),
    **B.INPUTS,
    "sense_max_mm": (10.0, "mm", 0.1, 500, "what holds a feedback or filtered input to its pin, at most (makers say close and give no figure)"),
    "related_max_mm": (10.0, "mm", 0.1, 500, "what belongs to a chip's pin or a plug (pull and series resistors, filters, an LED's resistor, "
                       "protection) to that pin, at most"),
    "spread": ("groups", "choice", ["even", "groups"], None, "where spare room goes: between the groups of related parts first and only then "
               "into them, or to all gaps alike"),
    "first_weight": (20.0, "weight", 0, 1000, "cost of a pair closer than a via and its clearances, in mm of wiring for each mm of that gap when "
                     "they touch: what every pair is to have before spare room is shared out (0 = off)"),
    "group_gap_mm": (6.0, "mm", 0, 200, "the gap between groups beyond which spare room goes into them"),
    "track_fill": (0.3, "ratio", 0.01, 1, "how much of a tile's room for tracks may be asked for before it counts as over-full (track_room.py)"),
    "track_weight": (3.0, "weight", 0, 1000, "cost per mm of track that finds no room in its tile (0 = off)"),
    "part_gaps": ("jlcpcb", "choice", [*assemblers(), "none"], None, "whose table of least gaps between kinds of part holds (data/part_gaps.json); "
                                                  "'none': min_gap_mm alone"),
    "min_gap_mm": (0.0, "mm", 0, 50, "the least gap between any two parts, where the table asks for less or has no figure"),
    "room_weight": (3.0, "weight", 0, 1000, "cost of a pair closer than the board's fair gap, in mm of wiring for each mm of that "
                                            "gap when they touch (0 = off)"),
    "room_fill_ratio": (0.8, "ratio", 0, 1, "the fair gap is where the parts, each grown by half of it, fill this share of the board"),
    "room_max_mm": (50.0, "mm", 0, 50, "... but no more than this"),
    "label_mm": (1.0, "mm", 0, 20, "height of a part's label: the target gap leaves room for one each"),
    "heat_gap_mm": (3.0, "mm", 0, 100, "an electrolytic capacitor to a warm part whose loss is not known (makers say to keep them away "
                                       "from heat and give no distance; 0 = off)"),
    # spacing between courtyards
    "spacing_table": ([[0.2, 1.5], [0.35, 1.0], [0.5, 0.6], [1.01, 0.3]], "table", 0, 50,
                      "default part spacing (mm) by board fill share: first row whose fill_below exceeds the fill"),
    "anchor_gap_mm": (0.25, "mm", 0, 10, "gap between a part and the chip pin it hugs (decap -> IC, Cin -> regulator)"),
    "fine_gap_mm": (0.8, "mm", 0, 10, "that gap round a fine-pitch chip (pads 0.65 mm apart or closer): room for its "
                                      "other pins' tracks and vias to get out between it and its caps"),
    "cluster_gap_mm": (0.4, "mm", 0, 10, "gap inside one cluster (a power stage, parts hugging one chip); never more "
                                         "than the default spacing"),
    "track_clearance_mm": (0.2, "mm", 0, 10, "partial placement: a new part's courtyard clear of existing tracks"),
    # greedy cost
    "ground_weight": (0.25, "weight", 0, 10, "wiring weight of a ground net (it is poured, not routed)"),
    "anchor_weight": (4.0, "weight", 0, 1000, "cost per mm a hugging part's pad is from its anchor pin"),
    "target_weight": (0.02, "weight", 0, 10, "tie-break cost per mm from the part's wiring target"),
    "decap_balance_weight": (30.0, "weight", 0, 1000, "decap sharing: cost of giving an IC pin a second cap while "
                                                      "another supply pin has none"),
    "reservoir_uf": (22.0, "uF", 0, 1e6, "a cap this big or bigger is the rail's reservoir: it is kept near the pin it "
                                         "serves (reservoir_max_mm), not against it"),
    "reservoir_max_mm": (15.0, "mm", 0, 1000, "a reservoir cap's pad at most this far from its pin"),
    "bulk_cap_uf": (1.0, "uF", 0, 1e6, "a cap this big or bigger counts as bulk (one goes to each regulator rail)"),
    "unknown_cap_uf": (0.1, "uF", 0, 1e6, "value assumed for a cap whose value can't be read"),
    "reg_bulk_bonus": (8.0, "weight", 0, 1000, "decap assignment: pull of a regulator's first bulk cap per rail"),
    "reg_small_penalty": (12.0, "weight", 0, 1000, "decap assignment: push of small / extra caps away from regulators"),
    "big_part_ratio": (0.04, "ratio", 0, 1, "a part with more than this share of the board area is placed early"),
    "refine_min_gain": (0.5, "weight", 0, 100, "refinement re-places a part only if its cost drops by more"),
    "lookahead_sites": (10, "count", 1, 100, "candidate spots tried for a regulator with its power stage"),
    "lookahead_first": (3, "count", 0, 20, "candidate spots tried for a cluster's first member"),
    "site_sep_mm": (2.0, "mm", 0, 100, "candidate spots of one part at least this far apart"),
    # annealing
    "loop_weight": (3.0, "weight", 0, 1000, "cost per mm of a switching regulator's hot-loop perimeter (0 = off)"),
    "sw_weight": (5.0, "weight", 0, 1000, "wiring weight of a switch-node net, relative to an ordinary net's 1"),
    "limit_weight": (1000.0, "weight", 0, 1e9, "cost per mm a hard limit is broken (annealing repairs it first)"),
    "together_weight": (2.0, "weight", 0, 1000, "constraints.together: cost per mm of group spread"),
    "apart_weight": (10.0, "weight", 0, 1000, "constraints.apart: cost per mm short of min_mm"),
    "hot_weight": (10.0, "weight", 0, 1000, "constraints.hot: cost per mm short of hot_spacing_mm, per pair"),
    "cross_weight": (2.0, "weight", 0, 1000, "cost of two signal nets' wiring crossing (each crossing tends to be a "
                                             "pair of vias), in mm of wiring; ground is left out"),
    "ground_wire_weight": (0.0, "weight", 0, 10, "annealing: wiring weight of a ground net; it is poured, and each pad has its own way into it"),
    "quiet_weight": (5.0, "weight", 0, 1000, "cost per mm of another net's wiring straight through a crystal and its capacitors"),
    "even_weight": (20.0, "weight", 0, 1000, "cost of parts crowded into one third of the board while others are bare (spacing.Even; 0 = off)"),
    "via_weight": (1.0, "weight", 0, 1000, "cost of each via place under a grid chip (BGA) that a part on the other side covers (via_room.py)"),
    "leash_weight": (5.0, "weight", 0, 1000, "cost per mm a decap / load cap drifts past its greedy distance"),
    "group_move_share": (0.12, "ratio", 0, 1, "share of annealing moves that shift a whole cluster"),
    "group_turn_share": (0.25, "ratio", 0, 1, "... of those, the ones that turn the cluster by 90 degrees instead"),
    "edge_hop_share": (0.3, "ratio", 0, 1, "share of a connector's annealing moves that put it on another board edge "
                                           "(the rest slide it along its own)"),
    "edge_turn_share": (0.1, "ratio", 0, 1, "share of a pin header's moves along its board edge that turn it end for end"),
    "swap_share": (0.15, "ratio", 0, 1, "share of single-part annealing moves that swap two similar parts"),
    "rotate_share": (0.15, "ratio", 0, 1, "... that rotate a part in place"),
    "relocate_share": (0.06, "ratio", 0, 1, "... that drop a part anywhere on the board (the rest are shifts)"),
    "limit_weight_loose": (30.0, "weight", 0, 1e9, "... while a layout that keeps them all is still looked for"),
    "reheat_ratio": (0.3, "ratio", 0, 1, "the best start's long run begins at this x the start temperature: it has had a short one"),
    "loose_mm": (1.0, "mm", 0.001, 100, "how many mm of the limits a move may give up at first, while they are looked for"),
    "limits_share": (0.6, "ratio", 0, 10, "how many tries go into that each round, as a share of an annealing chain's"),
    "limits_tries": (20_000, "count", 1, 100_000_000, "... at most this many each round"),
    "limits_rounds": (4, "count", 0, 100, "... and how many rounds at most, while a limit is missed"),
    "temp_start_ratio": (0.5, "ratio", 0, 100, "start temperature: this x the mean uphill step of a few probes"),
    "temp_end_ratio": (1e-3, "ratio", 0, 1, "end temperature: this x the start temperature"),
    "swap_area_ratio": (0.6, "ratio", 0, 1, "parts swap places only if their areas are within this ratio"),
    "move_radius_ratio": (0.3, "ratio", 0, 1, "largest annealing shift, as a share of the board's larger side"),
    "iterations_base": (10000, "count", 0, 10_000_000, "annealing iterations per chain at effort 1: base"),
    "iterations_per_part": (1200, "count", 0, 1_000_000, "... plus this per movable part"),
    "iterations_max": (200_000, "count", 1, 100_000_000, "... at most this per chain"),
}
LO_OPEN = {"decap_max_mm", "reservoir_uf", "reservoir_max_mm", "bulk_cap_uf", "unknown_cap_uf", "crystal_max_mm", "xtal_cap_max_mm", "stage_ratio", "sw_ratio", "loop_ratio",
           "fill_max_ratio", "big_part_ratio", "swap_area_ratio", "temp_start_ratio", "temp_end_ratio"}


def _rule_value(k, v):
    default, kind, lo, hi, _ = RULES[k]
    if kind == "names":
        if not isinstance(v, (list, tuple)) or not set(map(str, v)) <= set(lo):
            raise ValueError(f"rule {k} must be a list with some of {lo}, got {v!r}")
        return list(v)
    if kind == "choice":
        if v not in lo:
            raise ValueError(f"rule {k} must be one of {lo}, got {v!r}")
        return v
    if kind == "table":
        ok = isinstance(v, (list, tuple)) and v and all(
            isinstance(r, (list, tuple)) and len(r) == 2 and all(
                not isinstance(x, bool) and isinstance(x, (int, float)) and math.isfinite(x) and lo <= x <= hi
                for x in r) for r in v)
        if not ok or [r[0] for r in v] != sorted(r[0] for r in v):
            raise ValueError(f"rule {k} must be [[fill_below, mm], ...] sorted by fill_below, values {lo}..{hi}, "
                             f"got {v!r}")
        return [[float(a), float(b)] for a, b in v]
    if kind == "count":
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            raise ValueError(f"rule {k} must be a whole number {lo}..{hi}, got {v!r}")
        return v
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi \
            or (k in LO_OPEN and v <= lo):
        raise ValueError(f"rule {k} ({kind}) must be a number {'>' if k in LO_OPEN else '>='} {lo} and <= {hi}, "
                         f"got {v!r}")
    return float(v)


def validate_rules(rules) -> dict:
    """Rules with defaults filled in, or ValueError naming the bad key / value."""
    out = {k: (json_copy(d) if kind == "table" else list(d) if kind == "names" else d) for k, (d, kind, *_ ) in RULES.items()}
    if rules is None:
        return out
    if not isinstance(rules, dict):
        raise ValueError(f"rules must be a dict with keys {sorted(RULES)}, got {type(rules).__name__}")
    for k, v in rules.items():
        if k not in RULES:
            raise ValueError(f"unknown rule {k!r}; known: {sorted(RULES)}")
        out[k] = _rule_value(k, v)
    return out


def json_copy(v):
    return [list(r) for r in v]

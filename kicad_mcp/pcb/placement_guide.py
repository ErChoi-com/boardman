"""The placement rules in words, for whoever steers auto_place: a person or an agent. What the placer does by itself, which choices are
worth making for it, and every limit it keeps with what it means and why.

Everything here holds for any board. LIMITS has one entry for each limit by its name in bounds.NAMES (a test compares the two), so a
new limit can't be added without its words. What a limit comes to on one board is worked out from that board: for_board()."""
from __future__ import annotations

# name: (what it asks, why, what to do when it is missed)
LIMITS = {
    "factory": ("two parts no nearer than the assembler's own table allows for their kinds",
                "nearer, the machine that sets the parts, or the soldering, fails: the board can't be made",
                "more board, both sides, or fewer parts tied into that spot"),
    "copper": ("beside a chip a via with its clearances fits, between other parts a track",
               "without it the pins there can't be joined to anything",
               "give the chip room (constraints.room), or take what needn't be there to another place"),
    "voltage": ("parts whose pads carry very different volts stand as far apart as IPC-2221 asks for bare copper",
                "nearer, it can arc over, more so when dirty or damp",
                "set mains, battery and motor parts apart from logic: regions, apart"),
    "bending": ("a ceramic capacitor stays off the board's edges and screws",
                "the board bends there when it is broken out or screwed down, and a cracked ceramic capacitor shorts its rail",
                "let it stand further in; don't tie parts with ceramic capacitors to the edge"),
    "heat": ("a part that gives off heat stands far enough from wet capacitors, crystals, thermistors and other warm parts, on either side",
             "10 C more halves the life of a wet capacitor and moves a crystal's or a thermistor's reading",
             "warm parts in different regions, near an edge or on open copper; name them in constraints.hot when their watts aren't known"),
    "coils": ("two inductors, or an inductor and a crystal, stand so far apart that hardly 1% of one's field reaches the other",
              "nearer, one converter's ripple gets into the other or into the clock",
              "each converter in a region of its own, away from the crystal"),
    "inductance": ("a chip's supply capacitors stand at their pins, and the parts of a switching converter close together: input capacitor, "
                   "switch, diode or second switch, inductor",
                   "every mm of track is about half a nanohenry to a nanohenry; a fast current step through it dips the supply or rings",
                   "room round that chip, a side of its own for it, or its capacitors on the other side under it (sides='both')"),
    "stray": ("a crystal and its two capacitors stand at the chip's clock pins",
              "the tracks' own capacitance shifts the frequency and can keep the clock from starting",
              "keep the clock side of the chip free: nothing else needs to be there"),
    "drop": ("a regulator stands near enough to what it feeds that the track loses no more than the share of the volts allowed",
             "a long thin supply track wastes volts and warms up",
             "the regulator nearer to its heaviest load, or together with it"),
    "sense": ("what sets or filters a sensitive input (a feedback divider, a filter) stands at that pin",
              "a long high-impedance track picks up its neighbors, and the converter or the reading goes wrong",
              "its divider in the chip's region; noisy parts elsewhere"),
    "related": ("what belongs to one pin or plug (a pull or series resistor, an LED's resistor, a plug's protection) stands near it",
                "a series resistor or a protection part far from its pin no longer does its job",
                "that chip and its plug nearer to each other"),
    "escape": ("under and behind a ball-grid chip enough places stay free for the vias that its inner pads need",
               "an inner pad has no other way out; one that has no via place can't be joined at all",
               "no parts straight behind the chip but the capacitors that need it: a region elsewhere, or the top side, for the others"),
}

STEER = """What happens without you
 finish_board places every part, routes, pours ground, tidies the labels, runs KiCad's check, does that several ways side by side and keeps the
 best. Each placement works out its limits from the board's layers and clearances, the parts' sizes and the volts, amps and watts in the design's
 intent, and one that misses a limit is never called done. So give no coordinates for single parts: a part held by hand is in the way.

What is worth deciding: the few big things that a list of connections doesn't say (finish_board's `constraints`)
 A What each block is for, and so where it belongs. Power comes in at one end and flows through its converters to what it feeds; signals
   run from plug to protection to chip. Neighbors in that chain should be neighbors on the board.
 B regions {ref: "left" | "right" | "top" | "bottom" | "center" | "top left" ...}: which part of the board a big chip gets. A few chips only;
   their small parts follow by themselves. The chip with the most lines goes in the middle of what it talks to; two chips that share many
   lines stand side by side.
 C edge {ref: "left" ...}: the board edge a plug, a header or a button goes to, where its cable or a hand comes from.
 D rotation {ref: 0 | 90 | 180 | 270}: the angle, as KiCad shows it. Two uses: the chip in the middle turned so that the pins of its busiest
   lines face where those go (the search seldom finds that turn by itself, and it can halve the vias), and a plug or terminal block
   that finish_board says it can't tell the open side of.
 E at_pin {ref: "U2.5"}: which pin a capacitor is there for, when a rail has several chips and the values differ: a regulator's datasheet asks
   for its large one at its output.
 F apart [{refs, min_mm}], hot [refs]: warm parts, converters and radios away from clocks, sensors and wet capacitors.
 G room {ref: mm}: free space round a fine-pitch or ball-grid chip whose lines find no way out.
 H sides="both" with side {ref: "bottom"}: for a board that one side can't hold; sides="small" sends only small parts below, which is cheaper to solder. Tall parts stay on top.
 Fewer choices are better than many, and each has a reason that you could tell the board's owner.

The placer goes first, you judge its proposal
 It finds the exact spots better than any list of coordinates, and says itself what is weak in what it found. So start from its own layout:
 place(board={board_path, apply: false}) makes several and changes nothing. In its answer
   judgement.wants_room   parts that got less room than their lines ask for, and what stands there: another region for one of them (B), or G
   judgement.lines_cross  the lines between which chips cross most: turn one of these chips (D), or let two of them change places (B)
   judgement.far_apart    chips that share many lines and stand apart: regions side by side (B)
   limits_missed          which limit, by how much, and what it is for: the list of limits below says what helps
   other_layouts          where its other seeds put the big parts and what that cost: ideas to pick from, by `seed` or as regions
 Your part is what it can't know: what each block is for, where cables and hands come from, what gets warm, which of two layouts an engineer would
 rather build. Give it the one to three choices that follow, look at the judgement again, keep what got better, and only then route.

The rounds: two or three calls
 1 finish_board with the choices that held up in the placing. It takes minutes; it reports what it is at. check(layout=...) says how any board
   stands, render shows it.
 2 ok: done. Else read `trouble` (what is open or missed, where, what stood in the way, how much room was missing) and `next`.
 3 Change one or two choices that answer the biggest trouble, keep the others, call again. A worse board is never written over a better one.
   Where the same place fails twice, change a big choice (B, C, D, H) and not only the room.
 4 Stop when all is joined and kept, or when two rounds in a row brought nothing: then say what is left and what would settle it.
 `look_at` in the answer names what no rule calls an error. A single thing is mended by pcb_apply, not by another round.

Limits are not yours to bend. A rule can be changed (rules, layout_rules) when the owner or a datasheet says so, never to get ok: true.
Every rule that is not at its default is listed in the answer under `loosened`, with the limits that the layout would miss without it."""


def for_board(rules: dict, held: list[dict]) -> list[dict]:
    """The limits as they stand on one board: [{limit, asks, why, if_missed, on: how many, at_most_mm / at_least_mm: [least, most]}] and which are left out."""
    out = []
    for name, (asks, why, fix) in LIMITS.items():
        row, mine = {"limit": name, "asks": asks, "why": why, "if_missed": fix}, [h for h in held if h["bound"] == name]
        for k in ("at_most_mm", "at_least_mm"):
            if mm := sorted(h[k] for h in mine if h.get(k) is not None):
                row["on"], row[k] = len(mine), [round(mm[0], 2), round(mm[-1], 2)]
        if name in rules["without"]:
            row["LEFT_OUT"] = "rule without: this limit is not kept now"
        out.append(row)
    return out


BIG_PINS = 8            # a part with so many pads is named on its own; the rest only by the part they belong to


def board(snap: dict, rules: dict) -> dict:
    """What there is to decide about on a board: its size, the chips and plugs with what belongs to each, and which of them talk to which."""
    from . import part as P
    from . import placer
    from .spacing import group
    parts = [placer.Part(d) for d in snap["footprints"]]
    stages: list = []
    mcu = placer.classify(parts, stages, rules)
    real = [p for p in parts if p.pads and p.role != "fixed"]
    own: dict = {}
    for p in real:
        own.setdefault(group(p).ref, []).append(p.ref)
    heads = [p for p in real if own.get(p.ref) and (len(p.pads) >= BIG_PINS or p.role in ("connector", "regulator", "switch") or len(own[p.ref]) > 1)]
    at = {r: h for h in own for r in own[h]}
    on: dict = {}
    for p in real:
        for n in p.nets:
            if not n.startswith("unconnected-") and not P.is_ground(n) and not P.is_power(n):
                on.setdefault(n, set()).add(at[p.ref])
    names, lines = {p.ref for p in heads}, {}
    for n, who in on.items():
        who = sorted(who & names)
        for i, a in enumerate(who):
            for b in who[i + 1:]:
                lines[a, b] = lines.get((a, b), 0) + 1
    feeds: dict = {}
    for p in real:
        for n in p.nets:
            if P.is_power(n) and not P.is_ground(n) and at[p.ref] in names:
                feeds.setdefault(n, set()).add(at[p.ref])
    x0, y0, x1, y1 = snap["outline"]["bbox"]
    area = sum(p.area() for p in real)
    return {"mm": [round(x1 - x0, 1), round(y1 - y0, 1)], "copper_layers": (snap.get("tech") or {}).get("layers"), "parts": len(real),
            "courtyards_fill_one_side_by": round(area / ((x1 - x0) * (y1 - y0)), 2),
            "main": mcu.ref if mcu else None, "converters": [st["regulator"].ref for st in stages],
            "blocks": [{"ref": p.ref, "is": p.value, "package": p.fpid.rpartition(":")[2], "role": p.role, "pads": len(p.pads), "mm": [round(p.lbox[2] - p.lbox[0], 1), round(p.lbox[3] - p.lbox[1], 1)],
                        **({"locked_at": [round(p.x, 1), round(p.y, 1), p.side]} if p.fixed else {}), "brings": sorted(set(own[p.ref]) - {p.ref})}
                       for p in sorted(heads, key=lambda p: (-len(p.pads), p.ref))],
            "signal_lines_between": [{"parts": list(k), "lines": v} for k, v in sorted(lines.items(), key=lambda kv: (-kv[1], kv[0])) if v > 1 or len(lines) <= 40],
            "supplies": {n: sorted(who) for n, who in sorted(feeds.items()) if len(who) > 1}}

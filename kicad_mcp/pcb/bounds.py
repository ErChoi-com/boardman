"""The distances auto_place works between, as formulas of the board and its parts; every length is in mm.

    least gap       the most of   what the assembler's table asks for between the two kinds of part
                                  the copper that has to fit between their pads: one track and its two clearances, w + 2 c;
                                  a via and its two, d + 2 c, beside a chip, whose other pins have to get out there; one
                                  track for what belongs at its pin, unless the pins are 0.65 mm apart or closer
                                  (only as far as the board has room: never more than all parts could have alike)
                                  the IPC-2221 spacing for the volts between the two, where the intent gives them
    fair gap  g     a group (a chip or plug and what belongs to it) as one block, its parts a via and its clearances apart: the gap between
                    groups at which  sum of (sqrt(group) + g)^2 = room_fill_ratio x free area. Beyond group_gap_mm the rest goes
                    into the groups. With rule spread "even", for all parts alike:
                    sum over the parts of (width + g)(height + g) = room_fill_ratio x free area
                    free area: the outline less the keep-outs, both sides of it for a board placed on both
    target gap      the fair gap, but no more than a pair has a use for: a label each, and a track for every pin on their
                    fullest sides, 2 label + (n1 + n2)(w + c) + c; round a warm part also copper to cool on, a ring as wide
                    as takes its watts away at cool_k over the air: pi (r + s)^2 = P / (2 h cool_k)
    farthest        a supply capacitor: the pin's current steps by I in t and the loop's inductance may drop ripple x volts:
                        d = ripple V t / (I L') - its own length
                    a reservoir: the same, but the small capacitors beside it hold the rail meanwhile: t = C ripple V / I
                    a crystal and its capacitors: the track may add so many pF to the load, half of it seen: d = 2 dC / C'
                    a regulator's hot loop, its length: ring x Vin t / (I L')
                    a chip from the regulator that feeds it: drop x V w t / (rho I), w the track IPC-2221 wants for I
                    what sits at a feedback or a filtered input: a swing U in t on the next track, coupled by Cc per mm, may
                    move the pin by sense_mv:  d = v t / (Z Cc U)  into resistors Z,  d = v C / (Cc U)  into a capacitor C
                    a part that belongs to a pin: a tenth of the way a signal goes in its edge,  d = t / (10 sqrt(L' C'))
                    a plug's protection:  d = V / (L' 30 A / 0.8 ns),  V what the track may add to a discharge
                    L' and C' per mm of track over the plane below it: Z0 x delay and delay / Z0 of a microstrip
    heat            a part of P watts warms the board at r by  T(r) = P K0(r / l) / (2 pi G),  l = sqrt(G / 2 h): a thin
                    sheet that conducts G = sum of copper k t x its share + the FR-4, and loses h on both faces. The gap to what
                    ages or drifts with heat is where T has fallen to heat_rise_k (a wet capacitor lives half as long for
                    each 10 C) or heat_drift_k (a crystal, a thermistor)
    bending         strain falls off e-fold for each board thickness from an edge or a screw. A ceramic capacitor stands
                    where it is what its own bend test puts on it, 1 mm over a 90 mm span: d = T ln(edge / (6 T 1 / 90^2))
    coils           two of them couple at most k as magnets do, k = V / (4 pi r^3) between the middles, V their volume;
                    a crystal's loop picks up at most pickup_mv of  u0 Vin sqrt(V / (u0 L)) A / (4 pi r^3)

w, c and d are the default net class's, the stackup is the board's; currents, volts, losses and a crystal's figures are the
intent's (SOURCES). What none of them holds (the current step and its edge, the ripple allowed) is a rule with a default,
named under `assumed` until the caller sets it. Makers say "as close as possible" and give no formula, so their usual figures
(decap_max_mm and its like) stay the most that is allowed: the tighter of the two holds, and never less than the two pads can
stand from each other. The heat formula leaves out the board's edges, which hold heat in, and the common warmth of all parts,
which no placement changes (tests/test_bounds.py holds it against a finite-difference sheet)."""
from __future__ import annotations

import math
import re

from ..calc.calculators import MIL, ipc2221_area_mil2, microstrip
from ..calc.calculators_more import electrical_spacing_mm

SOURCES: list = []      # functions of a board's path that say what its schematic knows of the parts (checks/part_facts.py)
TECH = {"track": 0.2, "clearance": 0.2, "via": 0.6, "height": 1.53, "er": 4.5, "foil": 0.035, "copper_mm": 0.07, "thick": 1.6,
        "assumed": ["track 0.2, clearance 0.2, via 0.6 mm, 1.6 mm of FR-4 with two layers: this board was not asked"]}
CHIP_PADS = 6           # from this many pads on a part is a chip, whose other pins need a way out past what stands beside it
K_CU, K_FR4 = 0.390, 0.0003     # W / (mm K); FR-4 through and along it, the lower figure
U0 = 4e-7 * math.pi
RHO_CU = 1.72e-5         # ohm mm
BEND_TEST = 6 / 90 ** 2  # strain per mm of board thickness: 1 mm of bend over a 90 mm span (IEC 60384-22), three points
NAMES = ("factory", "copper", "voltage", "bending", "heat", "coils", "inductance", "stray", "drop", "sense", "related", "escape")     # rule `without`
GRID, PART_GRID = 0.25, 0.5      # mm, what decaps.py sets capacitors on, and the placer all else
SHORT = 10              # a track this many times shorter than the signal's edge is long takes no part in it
ESD_A_NS = 30 / 0.8     # a contact discharge of 8 kV: 30 A within 0.8 ns (IEC 61000-4-2)
GAIN_MARGIN = 5.0       # an oscillator's, as makers ask it (ST AN2867)
# the inputs no board file holds: name -> (default, kind, lowest, highest, what), as place_rules.RULES has them
INPUTS = {
    "pin_step_ma": (50.0, "mA", 0.001, 1e5, "the step in current a supply pin takes, for how far its capacitor may be"),
    "pin_edge_ns": (1.0, "ns", 0.001, 1e6, "... and how fast it takes it"),
    "ripple_ratio": (0.05, "ratio", 0.0001, 1, "... and how much of the rail's volts may be lost to it"),
    "rail_volts": (3.3, "V", 0.1, 1e4, "volts of a rail whose name and intent say none"),
    "xtal_stray_pf": (1.0, "pF", 0.001, 100, "what a crystal's tracks may add to its load, where the intent gives no load_pf and want"),
    "switch_edge_ns": (20.0, "ns", 0.01, 1e6, "how fast a switching regulator's current changes over in its hot loop"),
    "ring_ratio": (0.2, "ratio", 0.001, 10, "... and the spike allowed for it, as a share of Vin"),
    "coil_coupling": (0.01, "ratio", 1e-6, 1, "how much of one coil's field another may catch"),
    "pickup_mv": (50.0, "mV", 0.001, 1e5, "what a coil may induce in a crystal's loop"),
    "heat_rise_k": (10.0, "C", 0.1, 200, "how much a neighbour may warm a wet capacitor or another warm part"),
    "heat_drift_k": (5.0, "C", 0.1, 200, "... a crystal or a thermistor"),
    "cool_k": (40.0, "C", 1, 200, "how much warmer than the air a power part's own copper may be: how much room it likes round it"),
    "drop_ratio": (0.02, "ratio", 0.0001, 1, "how much of a rail's volts may be lost in the track from its regulator to a chip"),
    "sense_mv": (10.0, "mV", 0.0001, 1e5, "how far a neighbouring track may move a feedback or filtered input"),
    "esd_over_v": (150.0, "V", 0.1, 1e5, "how much the track from a plug to its protection may add to a discharge"),
    "side_coupling": (0.1, "ratio", 1e-6, 1, "how much of a track's capacitance is to the track beside it"),
    "edge_strain_ue": (5000.0, "1e-6", 1, 1e6, "the board's strain where it is broken off or screwed down"),
    "copper_share": (0.7, "ratio", 0.01, 1, "how much of the copper layers is there to spread heat"),
    "air_w_m2k": (10.0, "W/m2K", 0.5, 1000, "what each face loses to still air, radiation with it"),
}


def assumed(rules: dict, *names: str) -> list[str]:
    return [n for n in names if rules[n] == INPUTS[n][0]]


def rail_volts(net: str) -> float | None:
    """The volts a rail's name says: +3V3, +3.3VA, 12V, VDD_1V8; None when it says none."""
    m = re.search(r"(?<![\d.])(\d+)V(\d+)(?!\d)|(?<![\d.])(\d+(?:\.\d+)?)V(?!\d)", net, re.I)
    return float(f"{m[1]}.{m[2]}") if m and m[1] else float(m[3]) if m else None


def per_mm(width: float, tech: dict) -> tuple[float, float]:
    """(nH, pF) per mm of a track that wide on the outside, over the next copper layer."""
    line = microstrip(width, tech["height"], tech["er"], tech["foil"])
    return line["z0_ohm"] * line["delay_ps_per_mm"] / 1e3, line["delay_ps_per_mm"] / line["z0_ohm"]


# ----------------------------------------------------------------------------- gaps
def copper_room(chip: bool, tech: dict) -> float:
    return (tech["via"] if chip else tech["track"]) + 2 * tech["clearance"]


def fan_out(pins: int, length: float, tech: dict) -> float:
    """How deep (mm) the strip in front of a chip's side has to be for its pins to get away: the share of them that finds no track on
    their own side of the board, (layers - 1) / layers, takes a via each, in as many rows as the side's length asks for."""
    cell, layers = tech["via"] + tech["clearance"], tech.get("layers", 2)
    down = pins * (layers - 1) / layers
    return tech["clearance"] + cell * math.ceil(down * cell / max(length + cell, cell) - 1e-6) if down else tech["track"] + 2 * tech["clearance"]


def side_pins(p) -> int:
    """The connected pins on the fullest side of a part: the tracks that may have to leave there."""
    best = 0
    for axis in ("lx", "ly"):
        at = [pd[axis] for pd in p.pads if pd.get("net") and not pd["net"].startswith("unconnected-")]
        for edge in (min(at), max(at)) if at else ():
            best = max(best, sum(abs(v - edge) < 0.3 for v in at))
    return best


def of_use(a: int, b: int, tech: dict, label: float) -> float:
    """The widest gap two parts with a and b pins on their fullest sides have a use for."""
    return 2 * label + (a + b) * (tech["track"] + tech["clearance"]) + tech["clearance"]


# ----------------------------------------------------------------------------- how far at most
def _apart(p, pad, q, qad, least: float, beside: int = 0, grid: float = GRID) -> float:
    """How close the middles of two pads can come: the least gap, what lies between each and the nearest side of its own part,
    and how far off the grid may put it. beside: how many others of its size share the pin and stand next to it."""
    edge = lambda o, pd: max(0.0, min(pd["lx"] - o.solid[0], o.solid[2] - pd["lx"], pd["ly"] - o.solid[1], o.solid[3] - pd["ly"]))  # noqa: E731
    aside = beside / 2 * (min(p.solid[2] - p.solid[0], p.solid[3] - p.solid[1]) + least)
    return math.hypot(least + edge(p, pad) + edge(q, qad), aside) + grid / math.sqrt(2)


def _stray(ref: str, rules: dict, facts: dict) -> tuple[float, dict, list]:
    """The pF a crystal's tracks may add: what `want` leaves of its load, and what keeps the gain margin at 5."""
    x = (facts.get("crystals") or {}).get(ref) or {}
    can = {}
    load, want = x.get("load_pf"), re.search(r"([\d.]+)\s*%", str(x.get("want", "")))
    if load and want:
        can["of the load, by want"] = load * float(want[1]) / 100
    if load and all(x.get(k) for k in ("esr_ohm", "gm_ma_v", "freq_mhz")):
        c0, least = x.get("c0_pf", 0.0), x.get("min_margin") or GAIN_MARGIN
        margin = x["gm_ma_v"] / 1e3 / (4 * x["esr_ohm"] * (2 * math.pi * x["freq_mhz"] * 1e6) ** 2 * ((load + c0) * 1e-12) ** 2)
        can[f"until the gain margin is {least:g}"] = max(0.0, (load + c0) * (math.sqrt(margin / least) - 1))
    if not can:
        return rules["xtal_stray_pf"], {"stray_pf": rules["xtal_stray_pf"]}, assumed(rules, "xtal_stray_pf")
    return min(can.values()), {f"pF {k}": round(v, 2) for k, v in can.items()}, []


def farthest(p, pad, q, qad, advice: float, rules: dict, tech: dict, facts: dict, least: float, held_f: float = 0.0) -> dict:
    """How far p's pad may stand from q's, which it serves: {part, to, at_most_mm, by, formula_mm, advice_mm, inputs,
    assumed}. advice: the makers' figure. held_f: for a reservoir, the farads of the small capacitors on its rail."""
    L, C = per_mm(tech["track"], tech)
    if p.role in ("crystal", "xtal_cap"):
        pf, inputs, guess = _stray(p.ref if p.role == "crystal" else q.ref, rules, facts)
        inputs["pf_per_mm"] = round(C, 3)
        got = 2 * pf / C
    else:
        net = qad.get("net") or ""
        volts = (facts.get("volts") or {}).get(net.lstrip("/")) or rail_volts(net)
        guess = assumed(rules, "pin_step_ma", "ripple_ratio", *([] if held_f else ["pin_edge_ns"]), *([] if volts else ["rail_volts"]))
        volts = volts or rules["rail_volts"]
        drop, amps = rules["ripple_ratio"] * volts, rules["pin_step_ma"] / 1e3
        long = max(abs(a[k] - b[k]) for a in p.pads for b in p.pads for k in ("lx", "ly"))
        ns = held_f * drop / amps * 1e9 if held_f else rules["pin_edge_ns"]
        inputs = {"volts": volts, "drop_mv": round(drop * 1e3), "step_ma": rules["pin_step_ma"], "edge_ns": round(ns, 2),
                  "nh_per_mm": round(L, 3), "own_length_mm": round(long, 2)}
        got = drop * ns / amps / L - long
    apart = _apart(p, pad, q, qad, least)
    most = max(min(got, advice), apart)
    return {"part": p.ref, "to": f"{q.ref}.{qad.get('num')}", "at_most_mm": round(most, 2),
            "by": "the pads' own size" if most > min(got, advice) else "formula" if got < advice else "makers' advice",
            "formula_mm": round(got, 1), "advice_mm": advice, "inputs": inputs, "assumed": guess}


def hot_loop(ref: str, advice: float, width: float, rules: dict, tech: dict, facts: dict) -> dict:
    """How long a regulator's hot loop may be. advice: the figure that goes by its parts' sizes; without the regulator's
    current it stands alone."""
    buck = (facts.get("bucks") or {}).get(ref)
    out = {"part": ref, "to": "its hot loop", "at_most_mm": advice, "by": "its parts' sizes", "advice_mm": advice}
    if not buck:
        return {**out, "formula_mm": None, "not_known": "its current: give the intent its loads and rails"}
    L = per_mm(width, tech)[0]
    got = rules["ring_ratio"] * buck["vin"] * rules["switch_edge_ns"] / buck["amps"] / L
    return {**out, "at_most_mm": round(min(got, advice), 3), "by": "formula" if got < advice else out["by"], "formula_mm": round(got, 1),
            "inputs": {"vin": buck["vin"], "amps": round(buck["amps"], 2), "edge_ns": rules["switch_edge_ns"],
                       "spike_v": round(rules["ring_ratio"] * buck["vin"], 2), "nh_per_mm": round(L, 3)},
            "assumed": assumed(rules, "switch_edge_ns", "ring_ratio")}


def fed_from(net: str, amps: float, rules: dict, tech: dict, facts: dict) -> dict:
    """How far a chip that draws so many amps may stand from what feeds it."""
    volts = facts["volts"].get(net.lstrip("/")) or rail_volts(net) or rules["rail_volts"]
    wide = max(tech["track"], ipc2221_area_mil2(amps, 10) * MIL * MIL / tech["foil"])
    got = rules["drop_ratio"] * volts * wide * tech["foil"] / (RHO_CU * amps)
    return {"at_most_mm": round(got, 1), "by": "formula", "formula_mm": round(got, 1), "advice_mm": None, "assumed": assumed(rules, "drop_ratio"),
            "inputs": {"volts": volts, "amps": round(amps, 3), "drop_mv": round(rules["drop_ratio"] * volts * 1e3), "track_mm": round(wide, 2)}}


def sensitive(ohm: float | None, farad: float | None, swing: float, edge_ns: float, advice: float, rules: dict, tech: dict) -> dict:
    """How far the resistors, or the capacitor, that hold a sensitive input may stand from it."""
    pf = per_mm(tech["track"], tech)[1] * rules["side_coupling"]
    v = rules["sense_mv"] / 1e3
    got = v * farad / (pf * 1e-12 * swing) if farad else v * edge_ns * 1e-9 / (ohm * pf * 1e-12 * swing)
    return {"at_most_mm": round(min(got, advice), 2), "by": "formula" if got < advice else "makers' advice", "formula_mm": round(got, 1),
            "advice_mm": advice, "assumed": assumed(rules, "sense_mv", "side_coupling"),
            "inputs": {**({"farad": farad} if farad else {"ohm": round(ohm)}), "swing_v": swing, "edge_ns": edge_ns, "pf_per_mm": round(pf, 4)}}


def related(protects: bool, rules: dict, tech: dict) -> dict:
    """How far a part may stand from the pin it belongs to: short beside the signal's edge, or, for a plug's protection, by
    what a discharge adds over the track to it."""
    L, C = per_mm(tech["track"], tech)
    if protects:
        got, inputs = rules["esd_over_v"] / (L * ESD_A_NS), {"over_v": rules["esd_over_v"], "a_per_ns": ESD_A_NS, "nh_per_mm": round(L, 3)}
    else:
        got, inputs = rules["pin_edge_ns"] * 1e3 / math.sqrt(L * C * 1e3) / SHORT, {"edge_ns": rules["pin_edge_ns"], "ps_per_mm": round(math.sqrt(L * C * 1e3), 2)}
    advice = rules["related_max_mm"]
    return {"at_most_mm": round(min(got, advice), 2), "by": "formula" if got < advice else "our default", "formula_mm": round(got, 1), "advice_mm": advice,
            "inputs": inputs, "assumed": assumed(rules, "esd_over_v" if protects else "pin_edge_ns")}


# ----------------------------------------------------------------------------- volts and bending
def spacing_for_volts(volts: float) -> float:
    return electrical_spacing_mm(volts, "A6")


def bend_clear(rules: dict, tech: dict) -> float:
    return max(0.0, tech["thick"] * math.log(rules["edge_strain_ue"] * 1e-6 / (BEND_TEST * tech["thick"])))


# ----------------------------------------------------------------------------- heat
def k0(x: float) -> float:
    """The modified Bessel function K0, by Abramowitz and Stegun 9.8.5 and 9.8.6 (to 2e-7)."""
    if x <= 2:
        t, y = (x / 3.75) ** 2, x * x / 4
        i0 = 1 + t * (3.5156229 + t * (3.0899424 + t * (1.2067492 + t * (0.2659732 + t * (0.0360768 + t * 0.0045813)))))
        return -math.log(x / 2) * i0 - 0.57721566 + y * (0.42278420 + y * (0.23069756 + y * (0.03488590 + y * (
            0.00262698 + y * (0.00010750 + y * 0.00000740)))))
    y = 2 / x
    return math.exp(-x) / math.sqrt(x) * (1.25331414 + y * (-0.07832358 + y * (0.02189568 + y * (-0.01062446 + y * (
        0.00587872 + y * (-0.00251540 + y * 0.00053208))))))


def sheet(rules: dict, tech: dict) -> tuple[float, float]:
    """(G in W/K, l in mm) of the board as a sheet that conducts heat and loses it to the air."""
    G = K_CU * tech["copper_mm"] * rules["copper_share"] + K_FR4 * tech["thick"]
    return G, math.sqrt(G / (2 * rules["air_w_m2k"] * 1e-6))


def rise(watts: float, r: float, rules: dict, tech: dict) -> float:
    """C by which a part of that many watts warms the board r mm from its middle."""
    G, l = sheet(rules, tech)
    return watts * k0(max(r, 0.1) / l) / (2 * math.pi * G)


def cooler_than(limit: float, watts: float, rules: dict, tech: dict) -> float:
    """How far from its middle the part's warmth has fallen to `limit` C."""
    lo, hi = 0.1, 1000.0
    if rise(watts, lo, rules, tech) <= limit:
        return 0.0
    for _ in range(50):
        mid = math.sqrt(lo * hi)
        lo, hi = (mid, hi) if rise(watts, mid, rules, tech) > limit else (lo, mid)
    return lo


def cooling_ring(watts: float, w: float, h: float, rules: dict) -> float:
    """How wide a ring of copper round a w x h part takes its watts away."""
    return max(0.0, math.sqrt(watts / (2 * rules["air_w_m2k"] * 1e-6 * rules["cool_k"]) / math.pi) - math.sqrt(w * h / math.pi))


def losses(facts: dict) -> dict[str, tuple[float, str]]:
    """{ref: (watts, how it is known)}: the intent's, and a buck's shared out over its chip and diode. The coil's own
    loss needs its resistance, which nothing here gives: it stays in the chip's share."""
    out = dict(facts.get("watts") or {})
    for ref, b in (facts.get("bucks") or {}).items():
        if b["eff"]:
            all_ = b["vout"] * b["amps"] * (1 / b["eff"] - 1)
            d = min(b["diode_w"] or 0.0, all_)
            out[ref] = all_ - d, f"Vout I (1 / {b['eff']:g} - 1) less its diode"
            if d:
                out[b["diode"]] = d, "Vf I (1 - Vout / Vin)"
    return out


# ----------------------------------------------------------------------------- coils
def coils_apart(va: float, vb: float, rules: dict) -> float:
    """The distance between two coils' middles at which they couple by coil_coupling; va, vb their volumes in mm3."""
    return (math.sqrt(va * vb) / (4 * math.pi * rules["coil_coupling"])) ** (1 / 3)


def coil_to_loop(volume: float, henry: float, volts: float, loop_mm2: float, rules: dict) -> float:
    """... between a coil's middle and a loop at which it induces pickup_mv in it."""
    field = U0 * volts * math.sqrt(volume * 1e-9 / (U0 * henry)) * loop_mm2 * 1e-6 / (4 * math.pi)
    return (field / (rules["pickup_mv"] / 1e3)) ** (1 / 3) * 1e3


def facts_of(board_path: str) -> dict:
    """What the board's schematic and intent say of its parts, from SOURCES; {"not_known": why} when they can't be read."""
    out: dict = {}
    for ask in SOURCES:
        try:
            out.update(ask(board_path))
        except Exception as e:  # noqa: BLE001  (an intent that can't be read must not stop a placement: the answer says so)
            out["not_known"] = f"{type(e).__name__}: {e}"
    return out

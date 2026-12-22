"""The schematic wire router draws real wires between pins: the netlist afterwards is exactly the
nets that were asked for (no accidental shorts, nothing left open), no wire runs through a symbol
body, most connections are wires (labels only where no path exists), routing twice changes nothing,
and hostile input is refused cleanly.

Filled from tests/TEMPLATE_test.py with DiscordBot's property templates (quality/properties.py).
"""
from __future__ import annotations

import itertools
from pathlib import Path

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp import sch_router as R
from kicad_mcp import schematic as SC
from kicad_mcp import sexpr as S
from kicad_mcp.project import create_project
from kicad_mcp.sync import get_netlist

ALLOWED = (ValueError, KeyError, FileNotFoundError)
PARTS = [("Device:R", None), ("Device:C", None), ("Device:LED", None), ("Device:R", None),
         ("Amplifier_Operational:LM358", 1), ("Device:C", None)]
_n = itertools.count()


def _fresh(work):
    return create_project(str(work / f"r{next(_n)}"), "t")["schematic"]


def _gen_layout(rng):
    """3-6 parts in distinct slots of a 25.4 mm lattice (so bodies never overlap), random rotation,
    then random nets of 2-3 pins over most of their pins."""
    slots = rng.sample([(x, y) for x in range(4) for y in range(3)], rng.randint(3, 6))
    parts = [(rng.choice(PARTS), 50.8 + 25.4 * x, 50.8 + 25.4 * y, rng.choice([0, 90, 180, 270]))
             for x, y in slots]
    return {"parts": parts, "seed": rng.random(), "frac": rng.choice([0.6, 0.8, 1.0])}


def _build(work, c):
    import random
    sch = _fresh(work)
    pins = []
    for (lib, unit), x, y, rot in c["parts"]:
        r = SC.add_symbol(sch, lib, x, y, rotation_deg=rot, **({"unit": unit} if unit else {}))
        pins += [p["pin"] for p in SC.get_symbol_pins(sch, r["ref"])]
    rng = random.Random(c["seed"])
    rng.shuffle(pins)
    pins = pins[:max(2, int(len(pins) * c["frac"]))]
    nets, i = {}, 0
    while len(pins) - i >= 2:
        k = 3 if len(pins) - i >= 5 and rng.random() < 0.35 else 2
        nets[f"N{len(nets) + 1}"] = pins[i:i + k]
        i += k
    return sch, nets


def _groups(sch) -> set:
    return {frozenset(n["pins"]) for n in get_netlist(sch)["nets"] if len(n["pins"]) > 1}


def _segments(sch):
    tree = S.parse(Path(sch).read_text(encoding="utf-8"))
    out = []
    for w in S.find(tree, "wire"):
        pts = [(float(p[1]), float(p[2])) for p in S.find(S.first(w, "pts"), "xy")]
        out += list(zip(pts, pts[1:]))
    return out


def _through_body(seg, box) -> bool:
    """The wire's interior (its two ends excluded) touches the shape: crossing a drawn line counts,
    so does running along one. A wire may end on a pin, never inside or on a body."""
    (x1, y1), (x2, y2) = seg
    l, t, r, b = box
    e = 0.01
    if x1 == x2:
        lo, hi = min(y1, y2) + e, max(y1, y2) - e
        return l - e <= x1 <= r + e and lo <= b + e and hi >= t - e and lo < hi
    if y1 == y2:
        lo, hi = min(x1, x2) + e, max(x1, x2) - e
        return t - e <= y1 <= b + e and lo <= r + e and hi >= l - e and lo < hi
    return True  # a diagonal wire is a failure on its own


stats = {"wired": 0, "total": 0}


def test_routed_netlist_is_exactly_the_requested_nets(work):
    def run(c):
        sch, nets = _build(work, c)
        out = R.route_schematic(sch, nets)
        return sch, nets, out

    def holds(c, res):
        sch, nets, out = res
        want = {frozenset(p) for p in nets.values()}
        got = _groups(sch)
        assert got == want, f"netlist {sorted(map(sorted, got))} != requested {sorted(map(sorted, want))}; {out}"
        shapes = R.body_boxes(sch)
        for seg in _segments(sch):
            hit = [ref for ref, bs in shapes.items() for box in bs if _through_body(seg, box)]
            assert not hit, f"wire {seg} runs through {hit}"
            assert seg[0][0] == seg[1][0] or seg[0][1] == seg[1][1], f"diagonal wire {seg}"
        stats["wired"] += out["wired"]
        stats["total"] += out["connections"]
        return True

    P.postcondition(run, _gen_layout, holds, seeds=range(25))
    assert stats["total"] and stats["wired"] / stats["total"] >= 0.95, \
        f"only {stats['wired']}/{stats['total']} connections drawn as wires"


def test_routing_twice_changes_nothing(work):
    def act(c):
        sch, nets = c["built"]
        R.route_schematic(sch, nets)
        return sch

    def gen(rng):
        c = _gen_layout(rng)
        c["built"] = _build(work, c)
        R.route_schematic(*c["built"])
        return c

    P.idempotent_in_place(act, gen, observe=lambda c: Path(c["built"][0]).read_text(encoding="utf-8"), seeds=range(6))


def test_connect_pins_routes_around_parts(work):
    """connect_pins (the plain tool) now uses the router: the two pins and nothing else join."""
    def run(c):
        sch, nets = _build(work, c)
        a, b = next(iter(nets.values()))[:2]
        SC.connect_pins(sch, a, b)
        return sch, a, b

    def holds(c, res):
        sch, a, b = res
        assert _groups(sch) == {frozenset((a, b))}, _groups(sch)
        return True

    P.postcondition(run, _gen_layout, holds, seeds=range(8))


def test_hostile_routes_refused(work):
    sch = _fresh(work)
    SC.add_symbol(sch, "Device:R", 50.8, 50.8)
    SC.add_symbol(sch, "Device:R", 76.2, 50.8)
    before = Path(sch).read_text(encoding="utf-8")
    bad = [{"N1": ["R1.1"]}, {"N1": []}, {"N1": ["R9.1", "R1.1"]}, {"N1": ["R1.7", "R2.1"]},
           {"N1": ["R1.1", "R2.1"], "N2": ["R1.1", "R2.2"]}, {"": ["R1.1", "R2.1"]}, {"N1": "R1.1"},
           {"N1": [None, "R2.1"]}, [], {}, None, {"N1": ["R1.1", "R1.1"]}, {"a b(": ["R1.1", "R2.1"]}]
    P.never_crashes(lambda nets: R.route_schematic(sch, nets), lambda rng: rng.choice(bad),
                    allowed=ALLOWED, seeds=range(40))
    assert Path(sch).read_text(encoding="utf-8") == before, "a refused route changed the file"
    P.never_crashes(lambda p: R.route_schematic(p, {"N": ["R1.1", "R2.1"]}),
                    lambda rng: rng.choice([str(work / "missing.kicad_sch"), str(work), ""]),
                    allowed=ALLOWED + (IsADirectoryError, PermissionError), seeds=range(6))


def test_wires_cross_buses_but_never_run_along_or_end_on_them(work):
    """A bus across the path: the wire may cross it at right angles, never overlap it or end on it
    (and the netlist is still exactly the requested pair)."""
    from kicad_mcp import sch_units_buses as B

    def run(c):
        sch = _fresh(work)
        a = SC.add_symbol(sch, "Device:R", 50.8, 50.8, rotation_deg=90)["ref"]
        b = SC.add_symbol(sch, "Device:R", 50.8 + c["gap"], 50.8 + c["dy"], rotation_deg=90)["ref"]
        x = 50.8 + c["bx"]
        B.add_bus(sch, [[x, 30.48], [x, 88.9]])
        B.add_bus(sch, [[58.42, 50.8 + c["by"]], [x, 50.8 + c["by"]]])
        out = R.route_schematic(sch, {"N": [f"{a}.2", f"{b}.1"]})
        return sch, a, b, x, out

    def holds(c, res):
        sch, a, b, x, out = res
        assert _groups(sch) == {frozenset((f"{a}.2", f"{b}.1"))}
        assert out["wired"] == 1, out
        tree = S.parse(Path(sch).read_text(encoding="utf-8"))
        buses = [[(float(p[1]), float(p[2])) for p in S.find(S.first(w, "pts"), "xy")] for w in S.find(tree, "bus")]
        for (p, q) in _segments(sch):
            for bus in buses:
                for (u, v) in zip(bus, bus[1:]):
                    for end in (p, q):  # no wire end anywhere on a bus
                        assert not _on_seg(end, u, v), f"wire end {end} on bus {u}-{v}"
                    if (p[0] == q[0] == u[0] == v[0]) or (p[1] == q[1] == u[1] == v[1]):
                        lo, hi = max(min(p[0] + p[1], q[0] + q[1]), min(u[0] + u[1], v[0] + v[1])), \
                            min(max(p[0] + p[1], q[0] + q[1]), max(u[0] + u[1], v[0] + v[1]))
                        assert lo >= hi, f"wire {p}-{q} runs along bus {u}-{v}"
        return True

    P.postcondition(run, lambda rng: {"gap": rng.choice([20.32, 25.4, 30.48]), "dy": rng.choice([0, 7.62, -10.16]),
                                      "bx": rng.choice([10.16, 12.7]), "by": rng.choice([0, 0, 1.27, -2.54])},
                    holds, seeds=range(8))


def _on_seg(pt, u, v, e=0.01):
    return (min(u[0], v[0]) - e <= pt[0] <= max(u[0], v[0]) + e and
            min(u[1], v[1]) - e <= pt[1] <= max(u[1], v[1]) + e and
            abs((v[0] - u[0]) * (pt[1] - u[1]) - (v[1] - u[1]) * (pt[0] - u[0])) < e)


def test_nets_tapping_one_bus_stay_separate(work):
    """Two nets each fanned onto the same bus are still two nets to the router: both get routed."""
    from kicad_mcp import sch_units_buses as B

    def run(c):
        sch = _fresh(work)
        refs = [SC.add_symbol(sch, "Device:R", 50.8 + 25.4 * i, 76.2, rotation_deg=90)["ref"] for i in range(4)]
        B.add_bus(sch, [[38.1, 60.96], [140.97, 60.96]])
        for i, ref in enumerate(refs[:2]):  # left pin of R1, R2 tapped onto the bus by an entry + stub
            x = 50.8 + 25.4 * i - 3.81
            B.add_bus_entry(sch, x - 2.54, 60.96, 2.54, 2.54)
            SC.add_wire(sch, [[x, 63.5], [x, 76.2]])
        nets = {"A": [f"{refs[0]}.1", f"{refs[2]}.2"], "B": [f"{refs[1]}.1", f"{refs[3]}.2"]}
        if c["join"]:  # the two tapped pins themselves: not connected yet, so it must be routed
            nets = {"A": [f"{refs[0]}.1", f"{refs[1]}.1"]}
        if c["swap"]:
            nets = dict(reversed(list(nets.items())))
        return sch, nets, R.route_schematic(sch, nets)

    def holds(c, res):
        sch, nets, out = res
        assert not out["skipped_already_connected"], f"bus merged separate nets: {out}"
        assert out["connections"] == len(nets), out
        assert _groups(sch) == {frozenset(v) for v in nets.values()}, _groups(sch)
        return True

    P.postcondition(run, lambda rng: {"swap": rng.random() < 0.5, "join": rng.random() < 0.4}, holds,
                    seeds=range(5))


def test_a_label_stub_never_lands_on_a_neighbours_power_stub(work):
    """Catches: connect_power on a connector's middle pin ran its GND stub out and down past the next
    pin's stub end; label_pin then ended that pin's stub (and its label) on the GND wire, so the label
    net and GND became one net (a 3-pin connector shorted a divider's input to ground)."""
    sch = _fresh(work)
    SC.add_symbol(sch, "Connector_Generic:Conn_01x03", 120, 60)
    SC.label_pin(sch, "J1.1", "OUT")
    SC.connect_power(sch, "J1.2", "GND")
    SC.label_pin(sch, "J1.3", "IN")
    nets = {n["name"].lstrip("/"): set(n["pins"]) for n in get_netlist(sch)["nets"]}
    assert nets["GND"] == {"J1.2"}, nets
    assert nets["IN"] == {"J1.3"}, nets
    assert nets["OUT"] == {"J1.1"}, nets


# ----------------------------------------------------------------------------- crossings=False
WALL = frozenset({"RW1.2", "RW2.1"})   # the net the wall is: a short to it shows in the netlist


def _walled(work, parts, pitch=25.4, wall_x=63.5):
    """Parts in a row `pitch` apart with another net's wire standing between the first and the rest
    (longer than any way round within max_detour), a resistor on each end of it so it is a net."""
    sch = _fresh(work)
    for i, (lib, ref) in enumerate(parts):
        SC.add_symbol(sch, lib, 50.8 + pitch * i, 101.6, ref=ref)
    SC.add_symbol(sch, "Device:R", wall_x, 36.83, ref="RW1")    # pin 2 at y 40.64
    SC.add_symbol(sch, "Device:R", wall_x, 166.37, ref="RW2")   # pin 1 at y 162.56
    s = SC.Sch(sch)
    s.insert(SC._wire([(wall_x, 40.64), (wall_x, 162.56)]))
    s.save()
    return sch


def _wired_together(sch, a, b) -> bool:
    """Pins a and b are on one piece of wire (a label or power symbol joining them does not count),
    as the drawing check's floating_cap rule sees it."""
    from kicad_mcp.sch_drawing_check import _connectivity, _wires_and_labels
    s = SC.Sch(sch)
    segs, labels = _wires_and_labels(S.parse(s.text))
    _, _, phys, _ = _connectivity(s, segs, labels)
    return phys.find(("P", a)) == phys.find(("P", b))


def _crossings(sch) -> int:
    from kicad_mcp.sch_drawing_check import check_drawing
    from kicad_mcp.style import set_schematic_style
    set_schematic_style(sch, {"max_crossings": 0})
    return sum(1 for i in check_drawing(sch)["issues"] if i["kind"] == "wires_cross")


def _boxed(work):
    """R1 and R2 25.4 mm apart, R2 inside a closed box of another net's wire: no way in but across."""
    sch = _fresh(work)
    SC.add_symbol(sch, "Device:R", 50.8, 101.6, ref="R1")
    SC.add_symbol(sch, "Device:R", 76.2, 101.6, ref="R2")
    s = SC.Sch(sch)
    l, t, r, b = 63.5, 88.9, 88.9, 114.3
    for a, c in (((l, t), (r, t)), ((r, t), (r, b)), ((r, b), (l, b)), ((l, b), (l, t))):
        s.insert(SC._wire([a, c]))
    s.save()
    return sch


def test_without_crossings_a_blocked_net_is_labelled_not_drawn_across(work):
    """crossings=False: two resistor pins with another net's wire between them get labels and no
    wire crosses, and the reason says which it was: a way round that is too long (a wall), or no way
    but across (a closed box). With crossings allowed (the default) the same nets are one wire across."""
    for build, why in ((lambda: _walled(work, [("Device:R", "R1"), ("Device:R", "R2")]), "detour 162.6 mm for 25.4 mm"),
                       (lambda: _boxed(work), "no path without crossing a wire")):
        sch = build()
        out = R.route_schematic(sch, {"N": ["R1.1", "R2.1"]}, crossings=False)
        assert (out["wired"], out["labelled"], _crossings(sch)) == (0, 1, 0), out
        assert out["why_labelled"] == {"N": why}, out
        sch = build()
        out = R.route_schematic(sch, {"N": ["R1.1", "R2.1"]})
        assert (out["wired"], out["labelled"], _crossings(sch)) == (1, 0, 1), out


def test_a_capacitor_is_wired_to_the_pin_it_serves_in_any_pin_order(work):
    """crossings=False with must_wire / served_by: the cap's live side ends up on the same piece of
    wire as the served pin, whichever order the net lists its pins in, with a resistor between them
    or not: no label, one wire per connection, and kicad-cli's netlist is exactly the net asked for
    and the wall's own net (a forced wire joined to the net it crosses would merge the two)."""
    for parts, pins in (([("Device:R", "R1"), ("Device:C", "C1")], ["R1.1", "C1.1"]),
                        ([("Device:R", "R1"), ("Device:R", "R2"), ("Device:C", "C1")], ["R1.1", "R2.1", "C1.1"])):
        for order in itertools.permutations(pins):
            sch = _walled(work, parts)
            out = R.route_schematic(sch, {"N": list(order)}, crossings=False, must_wire=["C1.1"], served_by=["R1.1"])
            assert (out["labelled"], out["wired"], out["connections"]) == (0, len(pins) - 1, len(pins) - 1), (order, out)
            assert _groups(sch) == {frozenset(pins), WALL}, (order, _groups(sch))
            assert _crossings(sch) == 1, order   # only the one forced wire crosses, once


def test_a_forced_wire_is_only_drawn_where_it_serves_the_capacitor(work):
    """must_wire asks for nothing where the net has no served_by pin, and a wire that would not bring
    the cap its served pin is not forced: each blocked net is labelled, as without must_wire, and
    nothing crosses. A forced wire still keeps to max_length."""
    sch = _walled(work, [("Device:R", "R1"), ("Device:C", "C1")])
    out = R.route_schematic(sch, {"N": ["R1.1", "C1.1"]}, crossings=False, must_wire=["C1.1"], served_by=[])
    assert (out["wired"], out["labelled"], _crossings(sch)) == (0, 1, 0), out
    # the served pin is on the cap's side of the wall already: the resistor across it gets a label
    sch = _walled(work, [("Device:R", "R1"), ("Device:R", "R2"), ("Device:C", "C1")])
    out = R.route_schematic(sch, {"N": ["R1.1", "R2.1", "C1.1"]}, crossings=False, must_wire=["C1.1"], served_by=["R2.1"])
    assert (out["wired"], out["labelled"], _crossings(sch)) == (1, 1, 0), out
    assert _groups(sch) == {frozenset({"R1.1", "R2.1", "C1.1"}), WALL}, _groups(sch)
    # a part in the straight way makes the forced wire 43.2 mm for pins 25.4 mm apart: over max_length
    sch = _walled(work, [("Device:R", "R1"), ("Device:C", "C1")])
    SC.add_symbol(sch, "Device:R", 69.85, 96.52, ref="R9")
    out = R.route_schematic(sch, {"N": ["R1.1", "C1.1"]}, crossings=False, must_wire=["C1.1"], served_by=["R1.1"],
                            max_length=30.48)
    assert (out["wired"], out["labelled"], _crossings(sch)) == (0, 1, 0), out
    assert out["why_labelled"] == {"N": "43.2 mm, over max_length"}, out
    sch = _walled(work, [("Device:R", "R1"), ("Device:C", "C1")])
    SC.add_symbol(sch, "Device:R", 69.85, 96.52, ref="R9")
    out = R.route_schematic(sch, {"N": ["R1.1", "C1.1"]}, crossings=False, must_wire=["C1.1"], served_by=["R1.1"],
                            max_length=45.72)
    assert (out["wired"], out["labelled"]) == (1, 0) and _wired_together(sch, "C1.1", "R1.1"), out


def test_a_short_hop_may_cross_and_a_longer_one_may_not(work):
    """crossings=False: a wire no longer than signal_hop crosses the one wire in its way; one step
    longer and the net is labelled instead. A power rail's wire may be crossed by a longer hop (hop)."""
    def run(pitch, wall_x, rail=False, **kw):
        sch = _walled(work, [("Device:R", "R1"), ("Device:R", "R2")], pitch=pitch, wall_x=wall_x)
        if rail:
            SC.connect_power(sch, "RW1.1", "power:+3V3")
            SC.connect_power(sch, "RW1.2", "power:+3V3")
        out = R.route_schematic(sch, {"N": ["R1.1", "R2.1"]}, crossings=False, **kw)
        nets = {g for g in _groups(sch) if not g & {"RW1.1"}}   # a hop joined to the wire it crosses merges them
        assert (nets == {frozenset({"R1.1", "R2.1"}), WALL}) or rail, (pitch, kw, _groups(sch))
        assert frozenset({"R1.1", "R2.1"}) in _groups(sch), (pitch, kw, _groups(sch))
        return out["wired"], out["labelled"], _crossings(sch)
    assert run(10.16, 55.88) == (1, 0, 1)                    # 10.16 mm: at the signal limit
    assert run(11.43, 55.88) == (0, 1, 0)                    # 11.43 mm: over it
    assert run(11.43, 55.88, signal_hop=11.43) == (1, 0, 1)  # the limit is the argument
    assert run(11.43, 55.88, rail=True) == (1, 0, 1)         # the same wire over a rail: within hop (12.7)
    assert run(13.97, 55.88, rail=True) == (0, 1, 0)         # 13.97 mm over a rail: over hop
    assert run(10.16, 55.88, hop=0) == (0, 1, 0)             # no hops at all


def test_the_capacitor_is_served_wherever_the_tree_starts(work):
    """The cap alone on one side of the wall, a plain resistor and the served pin on the other,
    at two spacings and in both pin orders (so the tree starts at the cap in some, at the served pin
    in others): the cap's piece of wire always holds the served pin, by one forced wire aimed at it.
    Catches: the pins tried in distance order on the last turn, so the resistor is labelled first and
    the served pin then reaches the resistor, never the cap."""
    for down in (17.78, 22.86):
        for order in (["R1.1", "R2.1", "C1.1"], ["C1.1", "R2.1", "R1.1"]):
            sch = _fresh(work)
            SC.add_symbol(sch, "Device:C", 50.8, 101.6, ref="C1")
            SC.add_symbol(sch, "Device:R", 76.2, 101.6 - 17.78, ref="R2")
            SC.add_symbol(sch, "Device:R", 76.2, 101.6 + down, ref="R1")
            SC.add_symbol(sch, "Device:R", 63.5, 36.83, ref="RW1")
            SC.add_symbol(sch, "Device:R", 63.5, 166.37, ref="RW2")
            s = SC.Sch(sch)
            s.insert(SC._wire([(63.5, 40.64), (63.5, 162.56)]))
            s.save()
            out = R.route_schematic(sch, {"N": order}, crossings=False, must_wire=["C1.1"], served_by=["R1.1"],
                                    max_length=63.5)
            assert out["wired"] + out["labelled"] == out["connections"], (down, order, out)
            assert _groups(sch) == {frozenset(order), WALL}, (down, order, _groups(sch))
            assert _wired_together(sch, "C1.1", "R1.1"), (down, order, out)


# ----------------------------------------------------------------------------- order, rounds, max_length
def _three_spans(work):
    """Three two-pin nets of clearly different spans on one sheet: 12.7, 38.1 and 76.2 mm."""
    sch = _fresh(work)
    for i, (x1, x2) in enumerate(((50.8, 63.5), (50.8, 88.9), (50.8, 127.0))):
        y = 60.96 + 25.4 * i
        SC.add_symbol(sch, "Device:R", x1, y, ref=f"R{2 * i + 1}")
        SC.add_symbol(sch, "Device:R", x2, y, ref=f"R{2 * i + 2}")
    return sch, {"LONG": ["R5.1", "R6.1"], "SHORT": ["R1.1", "R2.1"], "MID": ["R3.1", "R4.1"]}


def test_nets_are_routed_shortest_first_and_failed_ones_first_in_the_next_round(work, monkeypatch):
    """The first round takes the nets by span, shortest first, whatever order they were given in; a
    round with failures is followed by one that starts with the failed nets; the round with the
    fewest failures is the one written, also when a later round is worse; a round without failures
    ends it. Catches: the given order kept, the last round kept instead of the best, rounds going on
    after a clean one."""
    sch, nets = _three_spans(work)
    real, rounds = R._route_pass, []
    script = [["LONG", "MID"], ["MID"], ["LONG", "MID"], ["LONG", "MID"]]   # what each round "fails"

    def fake(path, text0, nets_, order, *a, **k):
        out, blocks, failed, cost = real(path, text0, nets_, order, *a, **k)
        rounds.append(list(order))
        out["round"] = len(rounds)
        return out, blocks, list(script[len(rounds) - 1]), cost
    monkeypatch.setattr(R, "_route_pass", fake)
    out = R.route_schematic(sch, nets)
    assert rounds[0] == ["SHORT", "MID", "LONG"], rounds
    assert rounds[1][:2] == ["LONG", "MID"] and rounds[2][0] == "MID", rounds
    assert out["round"] == 2, (out["round"], rounds)          # the round with one failure, not the last
    assert len(rounds) <= 4
    rounds.clear()
    script[:] = [[]]
    sch2, nets2 = _three_spans(work)
    out = R.route_schematic(sch2, nets2)
    assert len(rounds) == 1 and out["round"] == 1, rounds     # nothing failed: no second round
    assert _groups(sch2) == {frozenset(v) for v in nets2.values()}


def test_a_wire_longer_than_max_length_becomes_labels(work):
    """max_length: pins 25.4 mm apart are wired with a limit of 30.48 mm and labelled with one of
    20.32 mm, the reason saying so; the netlist is the net asked for either way. A bad limit is refused."""
    for limit, want in ((30.48, (1, 0)), (20.32, (0, 1))):
        sch = _fresh(work)
        SC.add_symbol(sch, "Device:R", 50.8, 101.6, ref="R1")
        SC.add_symbol(sch, "Device:R", 76.2, 101.6, ref="R2")
        out = R.route_schematic(sch, {"N": ["R1.1", "R2.1"]}, max_length=limit)
        assert (out["wired"], out["labelled"]) == want, (limit, out)
        if want == (0, 1):
            assert out["why_labelled"] == {"N": "25.4 mm apart, over max_length"}, out
        assert _groups(sch) == {frozenset({"R1.1", "R2.1"})}
    for bad in (0, -1, True, float("nan")):
        try:
            R.route_schematic(sch, {"N": ["R1.1", "R2.1"]}, max_length=bad)
        except ValueError as e:
            assert "max_length" in str(e), e
        else:
            raise AssertionError(f"max_length={bad!r} was accepted")


def test_a_net_surely_too_long_for_a_wire_takes_its_labels_first(work, monkeypatch):
    """With max_length, a two-pin net whose pins are further apart than that goes first in the round
    (its labels are put down while there is room beside its pins), then the others shortest first;
    without max_length it is last, being the longest. Catches: the sure-label nets left in span order."""
    seen = []
    real = R._route_pass

    def spy(path, text0, nets_, order, *a, **k):
        seen.append(list(order))
        return real(path, text0, nets_, order, *a, **k)
    monkeypatch.setattr(R, "_route_pass", spy)
    sch, nets = _three_spans(work)
    out = R.route_schematic(sch, nets, max_length=50.8)
    assert seen[0] == ["LONG", "SHORT", "MID"], seen
    assert out["why_labelled"] == {"LONG": "76.2 mm apart, over max_length"} and out["wired"] == 2, out
    seen.clear()
    sch, nets = _three_spans(work)
    R.route_schematic(sch, nets)
    assert seen[0] == ["SHORT", "MID", "LONG"], seen

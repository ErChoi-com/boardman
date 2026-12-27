"""The schematic router draws wires a person would draw, and knows when not to:

  * a wire is never a long detour: when the best wire for a connection would be longer than
    max_detour x its Manhattan distance + 10 mm, the pins get a pair of net labels instead
    (max_detour=3 by default; a large max_detour lets the detour be drawn);
  * routing in one fixed order does not give up early: when the first net's shortest path takes
    the only way out for a later net and the first net has another way round, the router rips up
    and reroutes so that every net is a wire;
  * wires of different nets keep a grid line between them: parallel foreign wires on adjacent
    1.27 mm grid lines are rare (<= 5 % of the wire length on random small sheets);
  * the old promises still hold with max_detour given: exact netlist, no wire through a body,
    routing twice changes nothing;
  * a bad max_detour (< 1, NaN, a string) is refused with ValueError and the file is untouched.

Why: a wire that wanders 60 mm around a block of parts to join two pins 8 mm apart is harder to
read than two labels, a router that labels a net it could have wired leaves needless labels, and
wires hugging each other a grid apart read as one bus and invite mistakes.

The walls in the constructed cases are hierarchical sheet boxes: the router blocks a sheet's whole
box, so a wall's cells are exact and it has no pins to stretch the routing area.

Filled from tests/TEMPLATE_test.py with DiscordBot's property templates (quality/properties.py).
API assumed: kicad_mcp.sch.sch_router.route_schematic(schematic_path, nets, fallback="label",
label_kind="local", physical=False, max_detour=3.0) -> {"wired", "labelled", "connections", ...}.
"""
from __future__ import annotations

import itertools
import math
import random
from pathlib import Path

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.sch import hierarchy as H
from kicad_mcp.sch import sch_router as R
from kicad_mcp.sch import schematic as SC
from kicad_mcp.kicad import sexpr as S
from kicad_mcp.design.project import create_project
from kicad_mcp.design.sync import get_netlist

G = 1.27
PARTS = [("Device:R", None), ("Device:C", None), ("Device:LED", None), ("Device:R", None),
         ("Amplifier_Operational:LM358", 1), ("Device:C", None)]
_n = itertools.count()


def _fresh(work):
    return create_project(str(work / f"q{next(_n)}"), "t")["schematic"]


# ----------------------------------------------------------------------------- reading the sheet
def _groups(sch) -> set:
    return {frozenset(n["pins"]) for n in get_netlist(sch)["nets"] if len(n["pins"]) > 1}


def _k(x, y):
    return (round(float(x), 2), round(float(y), 2))


def _segments(sch):
    tree = S.parse(Path(sch).read_text(encoding="utf-8"))
    out = []
    for w in S.find(tree, "wire"):
        pts = [_k(p[1], p[2]) for p in S.find(S.first(w, "pts"), "xy")]
        out += [(a, b) for a, b in zip(pts, pts[1:]) if a != b]
    return out


def _labels(sch, head="label"):
    tree = S.parse(Path(sch).read_text(encoding="utf-8"))
    return [(str(lb[1]), _k(*S.first(lb, "at")[1:3])) for lb in S.find(tree, head)]


def _pins(sch) -> dict:
    s = SC.Sch(sch)
    return {p["pin"]: _k(p["x_mm"], p["y_mm"]) for _, _, t in s.placed() for p in SC._pin_positions(s, t)}


class _UF:
    def __init__(self):
        self.p = {}

    def find(self, a):
        self.p.setdefault(a, a)
        while self.p[a] != a:
            self.p[a] = self.p[self.p[a]]
            a = self.p[a]
        return a

    def union(self, a, b):
        self.p[self.find(a)] = self.find(b)


def _inside(pt, a, b, e=0.01) -> bool:
    if pt == a or pt == b:
        return False
    if abs((b[0] - a[0]) * (pt[1] - a[1]) - (b[1] - a[1]) * (pt[0] - a[0])) > e * max(1.0, math.dist(a, b)):
        return False
    return min(a[0], b[0]) - e <= pt[0] <= max(a[0], b[0]) + e and min(a[1], b[1]) - e <= pt[1] <= max(a[1], b[1]) + e


def _physical(sch):
    """What drawing alone joins (labels' names ignored): a wire joins its ends and any connection
    point (wire end, pin end, junction) on its middle; crossing wires only through a junction."""
    segs = _segments(sch)
    tree = S.parse(Path(sch).read_text(encoding="utf-8"))
    juncs = [_k(*S.first(j, "at")[1:3]) for j in S.find(tree, "junction")]
    pins = _pins(sch)
    attach = {p for s in segs for p in s} | set(juncs) | set(pins.values())
    uf = _UF()
    for i, (a, b) in enumerate(segs):
        for p in [a, b] + [p for p in attach if _inside(p, a, b)]:
            uf.union(("S", i), p)
    return uf, segs, pins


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


def _check_clean(sch, extra_boxes=()):
    shapes = [(ref, b) for ref, bs in R.body_boxes(sch).items() for b in bs] + list(extra_boxes)
    for seg in _segments(sch):
        assert seg[0][0] == seg[1][0] or seg[0][1] == seg[1][1], f"diagonal wire {seg}"
        hit = [ref for ref, box in shapes if _through_body(seg, box)]
        assert not hit, f"wire {seg} runs through {hit}"


# ----------------------------------------------------------------------------- building walled layouts
_OFF: dict = {}


def _offsets(work):
    """(pin number, outward) -> (rotation, dx, dy in cells from the symbol origin) for Device:R,
    measured on a scratch sheet rather than assumed."""
    if not _OFF:
        s = create_project(str(work / "offsets"), "o")["schematic"]
        for rot in (0, 90, 180, 270):
            r = SC.add_symbol(s, "Device:R", 127, 127, rotation_deg=rot)
            for p in r["pins"]:
                _OFF[(p["pin"].rsplit(".", 1)[1], tuple(p["outward"]))] = (
                    rot, round((p["x_mm"] - r["x_mm"]) / G), round((p["y_mm"] - r["y_mm"]) / G))
    return _OFF


class _Board:
    """A sheet drawn in (u, v) grid cells, mapped to the page by one of four orientations
    (as is, mirrored, transposed, both), so a router has no favourite direction to lean on."""

    def __init__(self, work, tf, span, origin=(30, 50)):
        self.sch = _fresh(work)
        self.work, self.tf, self.span, self.o = work, tf, span, origin
        self.walls = []

    def xy(self, u, v):
        if self.tf & 1:
            u = self.span - u
        if self.tf & 2:
            u, v = v, u
        return self.o[0] + u, self.o[1] + v

    def dir(self, du, dv):
        if self.tf & 1:
            du = -du
        if self.tf & 2:
            du, dv = dv, du
        return du, dv

    def wall(self, u0, u1, v0, v1):
        """A sheet box covering cells u0..u1 x v0..v1 (edges included: the router blocks them)."""
        (x0, y0), (x1, y1) = self.xy(u0, v0), self.xy(u1, v1)
        x0, x1 = sorted((x0, x1))
        y0, y1 = sorted((y0, y1))
        H.add_sheet(self.sch, f"W{len(self.walls)}", x0 * G, y0 * G, (x1 - x0) * G, (y1 - y0) * G)
        self.walls.append((f"wall{len(self.walls)}", (x0 * G, y0 * G, x1 * G, y1 * G)))

    def resistor(self, ref, pin, out, u, v):
        """Device:R whose pin `pin` ends at cell (u, v) pointing `out` (in u, v terms)."""
        rot, dx, dy = _offsets(self.work)[(pin, self.dir(*out))]
        x, y = self.xy(u, v)
        SC.add_symbol(self.sch, "Device:R", (x - dx) * G, (y - dy) * G, rotation_deg=rot, ref=ref)
        assert _pins(self.sch)[f"{ref}.{pin}"] == _k(x * G, y * G), "test construction: pin not where planned"


# ----------------------------------------------------------------------------- 1. long detours become labels
def _gen_wall(rng):
    return {"h": rng.choice([10, 12, 14]), "tf": rng.randrange(4),
            "mode": rng.choice(["default", "huge", "just_enough", "just_short"])}


def _build_wall(work, c):
    """A 3-cell-thick wall (u 0..2, v -h..h) between two resistor pins 6 cells (7.62 mm) apart:
    A.2 ends at (-2, 0) pointing at the wall, B.1 at (4, 0) pointing back. The only wire goes round
    an end of the wall: at least 2(h+1) + 6 cells long."""
    b = _Board(work, c["tf"], 2)
    b.wall(0, 2, -c["h"], c["h"])
    b.resistor("R1", "2", (1, 0), -2, 0)
    b.resistor("R2", "1", (-1, 0), 4, 0)
    return b


def test_long_detour_becomes_a_label_pair(work):
    def run(c):
        b = _build_wall(work, c)
        man = 6 * G
        best = (2 * (c["h"] + 1) + 6) * G  # shortest possible wire, in mm
        kw = {"default": {}, "huge": {"max_detour": 100.0},
              "just_enough": {"max_detour": (best + 25.4 - 10) / man},  # 25 mm of slack over the best wire
              "just_short": {"max_detour": (best - 2.54 - 10) / man}}[c["mode"]]
        out = R.route_schematic(b.sch, {"N": ["R1.2", "R2.1"]}, **kw)
        return b, out, best, kw

    def holds(c, res):
        b, out, best, kw = res
        assert _groups(b.sch) == {frozenset(("R1.2", "R2.1"))}, f"netlist {_groups(b.sch)}"
        uf, segs, pins = _physical(b.sch)
        joined = uf.find(pins["R1.2"]) == uf.find(pins["R2.1"])
        if c["mode"] in ("default", "just_short"):
            assert out["labelled"] == 1 and out["wired"] == 0, \
                f"a {best:.1f} mm detour for pins 7.62 mm apart was drawn ({kw}): {out}"
            assert not joined, "labelled, yet a wire joins the pins"
            names = [n for n, _ in _labels(b.sch)]
            assert len(names) == 2 and names[0] == names[1], f"want one pair of labels, got {names}"
        else:
            assert out["wired"] == 1 and out["labelled"] == 0, f"max_detour {kw} allows the detour: {out}"
            assert joined, "reported wired but the pins are not joined by wire"
            length = sum(math.dist(*s) for s in segs)
            assert length >= best - 0.01, f"wire {length:.1f} mm shorter than possible {best:.1f}: through the wall?"
        _check_clean(b.sch, b.walls)
        return True

    P.postcondition(run, _gen_wall, holds, seeds=range(12))


# ----------------------------------------------------------------------------- 2. rip-up and reroute
def _gen_channel(rng):
    lc = rng.choice([20, 24, 28])
    return {"lc": lc, "a": rng.randint(6, lc - 6), "ht": rng.randint(12, 16), "tf": rng.randrange(4)}


def _build_channel(work, c):
    """A one-cell channel along v = 0 between wall T (above) and walls B1, B2 (below, with a one-
    cell slot at u = a). Cells, channel u 0..lc:

          TTTTTTTTTTTTTTTTTTTTTTTTT        T: u 0..lc, v -1-ht..-1
     S1 -  . . . . . . . . . . . .  - S2  (channel, v = 0; S1.2 ends at (-3, 0), S2.1 at (lc+3, 0))
          BBBBBBBBBBBB . BBBBBBBBBBB       L1.1 ends in the slot at (a, 2), pointing up into it
          BBBBBBBBBBBB L BBBBBBBBBBB       (one cell down: the cell right at a pin end is kept free
                                            for that pin, the channel cell is only its second)
          BBBBBBBBBBBB | BBBBBBBBBBB       B1: u 0..a-1, B2: u a+1..lc, v 1..10
       L2.1 at (-1, D), pointing up, D = lc + 8 - a

    Net S = S1.2-S2.1, net L = L1.1-L2.1. L1.1's only way out is up into the channel and along it
    (left, then down to L2). S's shortest path is straight along the channel; its other way is
    round the top of T (lc + 2 ht + 10 cells, well under 3 x its Manhattan distance + 10 mm).
    By half-perimeter S (lc + 6 cells) is routed before L (lc + 8). One greedy pass in that order
    puts S in the channel; L1.1 can then only step onto S's wire and would have to bend on it or
    cross it into wall T, both forbidden, so L gets labels. A solution with both wired exists (S
    round the top, L along the channel), so a router that rips up and retries wires both."""
    lc, a, ht = c["lc"], c["a"], c["ht"]
    b = _Board(work, c["tf"], lc)
    b.wall(0, lc, -1 - ht, -1)
    b.wall(0, a - 1, 1, 10)
    b.wall(a + 1, lc, 1, 10)
    b.resistor("R1", "1", (0, -1), a, 2)            # L1, in the slot
    b.resistor("R2", "2", (1, 0), -3, 0)            # S1
    b.resistor("R3", "1", (-1, 0), lc + 3, 0)       # S2
    b.resistor("R4", "1", (0, -1), -1, lc + 8 - a)  # L2
    return b


NETS_LS = {"L": ["R1.1", "R4.1"], "S": ["R2.2", "R3.1"]}


def test_rip_up_wires_every_net_when_a_solution_exists(work):
    def run(c):
        premise = _build_channel(work, c)  # the greedy order by hand: S alone, then L alone
        R.route_schematic(premise.sch, {"S": NETS_LS["S"]})
        greedy = R.route_schematic(premise.sch, {"L": NETS_LS["L"]})
        b = _build_channel(work, c)
        return b, R.route_schematic(b.sch, NETS_LS), greedy

    def holds(c, res):
        b, out, greedy = res
        assert greedy["labelled"] == 1, f"test construction premise broken: S then L wired both {greedy}"
        assert out["wired"] == 2 and out["labelled"] == 0, f"a wired solution exists but got {out}"
        assert _groups(b.sch) == {frozenset(v) for v in NETS_LS.values()}, _groups(b.sch)
        uf, _, pins = _physical(b.sch)
        for name, (p, q) in NETS_LS.items():
            assert uf.find(pins[p]) == uf.find(pins[q]), f"net {name} not joined by wire"
        assert uf.find(pins["R1.1"]) != uf.find(pins["R2.2"]), "nets L and S shorted"
        assert not _labels(b.sch), f"labels drawn: {_labels(b.sch)}"
        _check_clean(b.sch, b.walls)
        return True

    P.postcondition(run, _gen_channel, holds, seeds=range(8))


# ----------------------------------------------------------------------------- 3. spacing between nets
def _gen_layout(rng):
    """3-6 parts in distinct slots of a 25.4 mm lattice (so bodies never overlap), random rotation,
    then random nets of 2-3 pins over most of their pins."""
    slots = rng.sample([(x, y) for x in range(4) for y in range(3)], rng.randint(3, 6))
    parts = [(rng.choice(PARTS), 50.8 + 25.4 * x, 50.8 + 25.4 * y, rng.choice([0, 90, 180, 270]))
             for x, y in slots]
    return {"parts": parts, "seed": rng.random(), "frac": rng.choice([0.6, 0.8, 1.0])}


def _build(work, c):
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


def _hugging(sch, nets) -> tuple[float, float]:
    """(length of wire running parallel to another net's wire one grid line (1.27 mm) away,
    total wire length). Each wire's net is the requested net its drawn component reaches."""
    uf, segs, pins = _physical(sch)
    owner = {uf.find(pins[p]): name for name, ps in nets.items() for p in ps}
    net = [owner.get(uf.find(("S", i)), f"?{i}") for i in range(len(segs))]
    hug = 0.0
    for i, j in itertools.combinations(range(len(segs)), 2):
        if net[i] == net[j]:
            continue
        (a, b), (c, d) = segs[i], segs[j]
        if a[1] == b[1] and c[1] == d[1] and abs(abs(a[1] - c[1]) - G) < 0.01:
            hug += max(0.0, min(max(a[0], b[0]), max(c[0], d[0])) - max(min(a[0], b[0]), min(c[0], d[0])))
        elif a[0] == b[0] and c[0] == d[0] and abs(abs(a[0] - c[0]) - G) < 0.01:
            hug += max(0.0, min(max(a[1], b[1]), max(c[1], d[1])) - max(min(a[1], b[1]), min(c[1], d[1])))
    return hug, sum(math.dist(*s) for s in segs)


def test_foreign_wires_keep_a_grid_line_apart(work):
    tally = {"hug": 0.0, "len": 0.0}

    def run(c):
        sch, nets = _build(work, c)
        R.route_schematic(sch, nets, max_detour=3.0)
        return sch, nets

    def holds(c, res):
        sch, nets = res
        hug, length = _hugging(sch, nets)
        tally["hug"] += hug
        tally["len"] += length
        assert hug <= 0.25 * length + 2.54, f"{hug:.1f} of {length:.1f} mm of wire hugs another net 1.27 mm away"
        return True

    P.postcondition(run, _gen_layout, holds, seeds=range(20))
    assert tally["len"] and tally["hug"] / tally["len"] <= 0.05, \
        f"{tally['hug']:.1f} of {tally['len']:.1f} mm ({100 * tally['hug'] / tally['len']:.1f} %) of wire runs " \
        "beside another net's wire one grid line away (want <= 5 %)"


# ----------------------------------------------------------------------------- 4. the old promises, with max_detour
def test_netlist_exact_and_clean_with_any_max_detour(work):
    def run(c):
        sch, nets = _build(work, c)
        out = R.route_schematic(sch, nets, max_detour=c["md"])
        return sch, nets, out

    def holds(c, res):
        sch, nets, out = res
        want = {frozenset(p) for p in nets.values()}
        assert _groups(sch) == want, f"netlist {sorted(map(sorted, _groups(sch)))} != {sorted(map(sorted, want))}"
        _check_clean(sch)
        assert out["wired"] + out["labelled"] == out["connections"], out
        return True

    P.postcondition(run, lambda rng: {**_gen_layout(rng), "md": rng.choice([1.0, 1.5, 3.0, 10.0])}, holds,
                    seeds=range(12))


def test_routing_twice_changes_nothing_with_max_detour(work):
    def gen(rng):
        c = _gen_layout(rng)
        c["md"] = rng.choice([1.0, 3.0])
        c["built"] = _build(work, c)
        R.route_schematic(*c["built"], max_detour=c["md"])
        return c

    def act(c):
        sch, nets = c["built"]
        R.route_schematic(sch, nets, max_detour=c["md"])

    P.idempotent_in_place(act, gen, observe=lambda c: Path(c["built"][0]).read_text(encoding="utf-8"),
                          seeds=range(5))


# ----------------------------------------------------------------------------- 5. hostile max_detour
def test_bad_max_detour_refused(work):
    sch = _fresh(work)
    SC.add_symbol(sch, "Device:R", 50.8, 50.8)
    SC.add_symbol(sch, "Device:R", 76.2, 50.8)
    before = Path(sch).read_bytes()
    bad = [0.999, 0, 0.5, -1, -math.inf, float("nan"), "3", "abc", [3], {"x": 3}]

    def check(md):
        try:
            R.route_schematic(sch, {"N": ["R1.1", "R2.1"]}, max_detour=md)
        except ValueError:
            pass
        else:
            raise AssertionError(f"max_detour={md!r} accepted")
        assert Path(sch).read_bytes() == before, f"refused max_detour={md!r} changed the file"

    P.for_all(lambda rng: rng.choice(bad), check, seeds=range(30))
    for md in bad:
        check(md)
    P.never_crashes(lambda md: R.route_schematic(sch, {"N": ["R1.1", "R2.1"]}, max_detour=md),
                    lambda rng: rng.choice(bad), allowed=(ValueError,), seeds=range(20))
    assert Path(sch).read_bytes() == before

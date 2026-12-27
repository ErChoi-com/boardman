"""Standard schematic drawing practice is checked on every sheet: check_drawing (check_board's
'drawing' section, so every exported board suite too) fails a sheet that breaks it, naming the part:

- floating_cap   a capacitor whose non-ground side is not wired to a chip / crystal / connector pin
                 on its net when that net has such a pin on the sheet (a decap joined only through
                 power symbols, a crystal load cap joined only by a label)
- text_overlap   a reference, value or label on another text, on a body, or under a wire (a failure,
                 not a cosmetic warning)
- too_close      two part bodies closer than the clearance (default 1.27 mm), not only overlapping
- power_sideways a power symbol not upright (GND points down, supplies up)
- cap_far_from_pin a cap wired to its chip but parked further than the style's decap_max from the
                 chip's power pin (a row of decaps off in a corner)
- unwired_part   a part with nothing joined to any of its pins

Mistakes these catch: a check that misses a floating decap because its netlist is right, a text
collision reported only as a warning, two parts drawn touching, an upside-down GND passing.
Each case builds a small sheet with the tools, checks it passes as made, then puts one mistake in.
"""
from __future__ import annotations

import re
from pathlib import Path

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.sch import sch_drawing_check as D
from kicad_mcp.sch import sch_power as SP
from kicad_mcp.sch import schematic as SC
from kicad_mcp.sch import sch_router as R
from kicad_mcp.checks.design_check import check_board
from kicad_mcp.design.project import create_project

# (lib id, supply pin, ground pin)
CHIPS = [("Regulator_Linear:AMS1117-3.3", "3", "1"),
         ("Interface_CAN_LIN:TJA1051T-3", "3", "2"),
         ("Memory_Flash:W25Q32JVSS", "8", "4")]
RAILS = ["+3V3", "+5V"]
_n = [0]


def _sheet(work, c):
    """A chip with its decap wired beside its supply pin, ground pin to GND: clean as made."""
    _n[0] += 1
    sch = create_project(str(work / f"d{_n[0]}"), "brd")["schematic"]
    lib, vcc, gnd = c["chip"]
    SC.add_symbol(sch, lib, c["x"], c["y"], ref="U1", value=lib.split(":")[1])
    SP.decouple(sch, f"U1.{vcc}", rail=c["rail"])
    SC.connect_power(sch, f"U1.{gnd}", "GND")
    return sch


def _gen(rng):
    return {"chip": rng.choice(CHIPS), "rail": rng.choice(RAILS),
            "x": rng.choice([101.6, 127.0, 152.4]), "y": rng.choice([88.9, 101.6, 114.3])}


def _kinds(sch, *kinds, **kw):
    return [i for i in D.check_drawing(str(sch), **kw)["issues"] if i["kind"] in kinds]


def _clean_of(*kinds, **kw):
    def check(x):
        bad = _kinds(x["sch"], *kinds, **kw)
        assert not bad, "; ".join(f"{i['kind']}: {i['what']}" for i in bad)
    return check


def _case(work):
    def gen(rng):
        c = _gen(rng)
        c["sch"] = _sheet(work, c)
        return c
    return gen


def _far_cap(x):
    """A second cap on the chip's rail, far off on its own, joined only by power symbols."""
    sch = x["sch"]
    r = SC.add_symbol(sch, "Device:C", 40.64, 40.64, value="100n")["ref"]
    SC.connect_power(sch, f"{r}.1", x["rail"])
    SC.connect_power(sch, f"{r}.2", "GND")
    x["bad"] = r


def test_floating_decap_fails(work):
    P.catches(_clean_of("floating_cap"), _case(work), break_it=_far_cap, named=lambda x: [x["bad"]],
              seeds=range(4))


def test_decap_wired_but_parked_away_fails(work):
    """A second decap wired to the chip's supply pin, but drawn off in a corner: wired, so not floating,
    still too far from the pin it serves. The distance is the style's decap_max."""
    def break_it(x):
        sch, (_, vcc, _) = x["sch"], x["chip"]
        r = SC.add_symbol(sch, "Device:C", 40.64, 40.64, value="100n")["ref"]
        SC.connect_pins(sch, f"U1.{vcc}", f"{r}.1")
        SC.connect_power(sch, f"{r}.2", "GND")
        assert not _kinds(sch, "floating_cap")
        x["bad"] = r
    P.catches(_clean_of("cap_far_from_pin"), _case(work), break_it=break_it, named=lambda x: [x["bad"]],
              seeds=range(3))

    def f(c):
        sch = _sheet(work, c)
        far = D._sheet(Path(sch), decap_max=1.0)
        return [i for i in far if i["kind"] == "cap_far_from_pin"], D._sheet(Path(sch), decap_max=0.0)
    P.postcondition(f, _gen, lambda c, out: (out[0] and not any(i["kind"] == "cap_far_from_pin" for i in out[1]))
                    or (_ for _ in ()).throw(AssertionError(out)), seeds=range(2))


def test_a_part_with_nothing_wired_fails(work):
    """A resistor dropped on the sheet with no wire, label or power symbol on either pin fails, and so does
    one whose only connections are a stub to nowhere or a local label used nowhere else; one with both
    pins marked not connected, with a global label on one pin, or with a global label or a power symbol
    sat right on a pin end (no wire at all), or two sharing a local label, does not."""
    def break_it(x):
        x["bad"] = SC.add_symbol(x["sch"], "Device:R", 50.8, 139.7, value="10k")["ref"]
    P.catches(_clean_of("unwired_part"), _case(work), break_it=break_it, named=lambda x: [x["bad"]],
              seeds=range(2))

    def f(c):
        sch = _sheet(work, c)
        a = SC.add_symbol(sch, "Device:R", 50.8, 139.7, value="10k")["ref"]
        b = SC.add_symbol(sch, "Device:R", 76.2, 139.7, value="10k")["ref"]
        for q in ("1", "2"):
            SC.add_no_connect(sch, f"{a}.{q}")
        SC.label_pin(sch, f"{b}.1", "SPARE", kind="global")
        for x, put in ((101.6, lambda q: SC.add_label(sch, "TAP", q["x_mm"], q["y_mm"], kind="global")),
                       (127.0, lambda q: SC.add_symbol(sch, "power:GND", q["x_mm"], q["y_mm"]))):
            r = SC.add_symbol(sch, "Device:R", x, 139.7, value="10k")["ref"]
            put(SC._pin_xy(SC.Sch(sch), f"{r}.2"))
        pair = [SC.add_symbol(sch, "Device:R", x, 165.1, value="10k")["ref"] for x in (50.8, 76.2)]
        for r in pair:
            SC.label_pin(sch, f"{r}.1", "SHARED")
        bad = [SC.add_symbol(sch, "Device:R", x, 190.5, value="10k")["ref"] for x in (50.8, 76.2)]
        SC.label_pin(sch, f"{bad[0]}.1", "LONELY")              # a local label used nowhere else
        q = SC._pin_xy(SC.Sch(sch), f"{bad[1]}.1")
        SC.add_wire(sch, [[q["x_mm"], q["y_mm"]], [q["x_mm"], q["y_mm"] - 5.08]])   # a stub to nowhere
        got = {w["what"].split()[0] for w in _kinds(sch, "unwired_part")}
        return sorted(got ^ set(bad))
    P.postcondition(f, _gen, lambda c, out: not out or (_ for _ in ()).throw(AssertionError(out)), seeds=range(2))


def test_crystal_load_cap_joined_by_label_fails(work):
    """Crystal caps wired to the crystal pass; one joined to its crystal pin only by a net label fails."""
    def gen(rng):
        _n[0] += 1
        sch = create_project(str(work / f"x{_n[0]}"), "brd")["schematic"]
        x0 = rng.choice([101.6, 127.0])
        SC.add_symbol(sch, "Device:Crystal", x0, 76.2, ref="Y1", value="8MHz")
        for i, pin in enumerate(("1", "2")):
            p = SC._pin_xy(SC.Sch(sch), f"Y1.{pin}")
            cx = p["x_mm"] + p["outward"][0] * 5.08
            SC.add_symbol(sch, "Device:C", cx, 88.9, ref=f"C{i + 1}", value="18p")
            top = SC._pin_xy(SC.Sch(sch), f"C{i + 1}.1")
            SC.add_wire(sch, [[p["x_mm"], p["y_mm"]], [cx, p["y_mm"]], [top["x_mm"], top["y_mm"]]])
            SC.connect_power(sch, f"C{i + 1}.2", "GND")
        return {"sch": sch}

    def break_it(x):
        sch = x["sch"]
        SC.add_symbol(sch, "Device:C", 50.8, 139.7, ref="C9", value="18p")
        SC.label_pin(sch, "C9.1", "XTAL_IN")
        SC.label_pin(sch, "Y1.1", "XTAL_IN")
        SC.connect_power(sch, "C9.2", "GND")
        x["bad"] = "C9"

    P.catches(_clean_of("floating_cap"), gen, break_it=break_it, named=lambda x: [x["bad"]], seeds=range(3))


def test_cap_grounded_by_a_label_is_still_checked(work):
    """A cap whose ground side reaches GND through a net label (not a power symbol) is still a decap: left
    on its own and joined to the rail by name, it fails. Mistake: only power symbols counted as ground."""
    def break_it(x):
        sch = x["sch"]
        r = SC.add_symbol(sch, "Device:C", 40.64, 40.64, value="100n")["ref"]
        SC.connect_power(sch, f"{r}.1", x["rail"])
        SC.label_pin(sch, f"{r}.2", "AGND")       # its only ground: a label shared with a resistor
        t = SC.add_symbol(sch, "Device:R", 66.04, 40.64, value="0")["ref"]
        SC.label_pin(sch, f"{t}.1", "AGND")
        SC.add_no_connect(sch, f"{t}.2")
        x["bad"] = r
    P.catches(_clean_of("floating_cap"), _case(work), break_it=break_it, named=lambda x: [x["bad"]],
              seeds=range(2))


def test_bulk_cap_with_no_chip_on_its_rail_is_not_floating(work):
    """A cap on a rail no chip on the sheet uses (bulk cap at a connector sheet) is not a floating
    decap: nothing to wire it to. Mistake: the rule firing on every rail-to-GND cap."""
    def f(c):
        _n[0] += 1
        sch = create_project(str(work / f"b{_n[0]}"), "brd")["schematic"]
        SC.add_symbol(sch, "Device:C", 101.6, 101.6, ref="C1", value=c["v"])
        SC.connect_power(sch, "C1.1", c["rail"])
        SC.connect_power(sch, "C1.2", "GND")
        return _kinds(sch, "floating_cap")

    P.postcondition(f, lambda rng: {"v": rng.choice(["10u", "100n"]), "rail": rng.choice(RAILS)},
                    lambda c, out: not out or (_ for _ in ()).throw(AssertionError(out)), seeds=range(2))


def test_cap_wired_to_a_two_pin_load_is_not_floating(work):
    """A cap wired beside a motor (or buzzer) on a chip's rail is placed for that load and passes;
    the same cap joined only by power symbols still fails. Mistake: counting only chips, crystals
    and connectors as what a cap may sit beside, so a cap at the motor was told to move to the
    regulator."""
    def gen(rng):
        c = _gen(rng)
        sch = c["sch"] = _sheet(work, c)
        lib = rng.choice(["Motor:Motor_DC", "Device:Buzzer"])
        SC.add_symbol(sch, lib, 50.8, 139.7, ref="M1" if lib.startswith("Motor") else "BZ1", value="load")
        load = "M1" if lib.startswith("Motor") else "BZ1"
        SC.connect_power(sch, f"{load}.1", c["rail"])
        SC.connect_power(sch, f"{load}.2", "GND")
        p = SC._pin_xy(SC.Sch(sch), f"{load}.1")
        cx = p["x_mm"] - 10.16
        SC.add_symbol(sch, "Device:C", cx, p["y_mm"] + 3.81, ref="C9", value="100n")
        top = SC._pin_xy(SC.Sch(sch), "C9.1")
        SC.add_wire(sch, [[p["x_mm"], p["y_mm"]], [top["x_mm"], p["y_mm"]], [top["x_mm"], top["y_mm"]]])
        SC.connect_power(sch, "C9.2", "GND")
        return c

    P.catches(_clean_of("floating_cap"), gen, break_it=_far_cap, named=lambda x: [x["bad"]], seeds=range(3))


def _move_field_onto(sch, ref, field, onto_ref, onto_field):
    """Put one text's position on another's (a test-only edit of the file)."""
    text = Path(sch).read_text(encoding="utf-8")
    s = SC.Sch(sch)
    at_of = {}
    for _, _, t in s.placed():
        r = SC._prop(t, "Reference")
        for p in t:
            if isinstance(p, list) and p and p[0] == "property" and p[1] in ("Reference", "Value"):
                a = next(q for q in p if isinstance(q, list) and q and q[0] == "at")
                at_of[(r, p[1])] = a
    src, dst = at_of[(ref, field)], at_of[(onto_ref, onto_field)]
    val = next(SC._prop(t, field) for _, _, t in s.placed() if SC._prop(t, "Reference") == ref)
    pat = re.compile(r'(\(property "%s" "%s"\s*\(at )[-\d.]+ [-\d.]+' % (field, re.escape(val)))
    new, n = pat.subn(lambda m: f"{m.group(1)}{dst[1]} {dst[2]}", text, count=1)
    assert n == 1, (ref, field, src)
    Path(sch).write_text(new, encoding="utf-8")


def test_text_on_text_fails(work):
    def break_it(x):
        cap = next(r for r in R.body_boxes(x["sch"]) if r.startswith("C"))
        _move_field_onto(x["sch"], cap, "Value", "U1", "Reference")
        x["bad"] = cap
    P.catches(_clean_of("text_overlap"), _case(work), break_it=break_it, named=lambda x: [x["bad"]],
              seeds=range(3))


def test_parts_closer_than_the_clearance_fail(work):
    """A resistor drawn 0.6 mm off the chip's body (not overlapping) breaks the clearance."""
    def break_it(x):
        sch = x["sch"]
        box = R.symbol_boxes(sch)["U1"]
        r = SC.add_symbol(sch, "Device:R", 0, 0, ref="R9", value="10k", rotation_deg=90)["ref"]
        rb = R.symbol_boxes(sch)[r]  # its body with the symbol at the origin
        # the tools snap to the grid, so the off-grid spot (left edge 0.6 mm right of the chip) is
        # written into the file directly
        px, py = round(box[2] + 0.6 - rb[0], 3), round(((box[1] + box[3]) / 2) / 1.27) * 1.27
        text = Path(sch).read_text(encoding="utf-8")
        i = text.index('(property "Reference" "R9"')
        j = text.rindex("(at 0 0 90)", 0, i)
        Path(sch).write_text(text[:j] + f"(at {px} {py} 90)" + text[j + len("(at 0 0 90)"):], encoding="utf-8")
        nb = R.symbol_boxes(sch)[r]
        gap = nb[0] - box[2]
        assert 0 < gap < 1.27, f"setup: gap {gap}"
        x["bad"] = r
    P.catches(_clean_of("too_close", "parts_overlap"), _case(work), break_it=break_it,
              named=lambda x: [x["bad"]], seeds=range(3))


def test_clearance_is_a_parameter(work):
    """The same sheet passes at a small clearance and fails at a huge one: the gap is not hard-coded."""
    def f(c):
        sch = _sheet(work, c)
        return (_kinds(sch, "too_close", clearance_mm=0.0), _kinds(sch, "too_close", clearance_mm=60.0))

    def holds(c, out):
        small, huge = out
        assert not small, small
        assert huge, "a 60 mm clearance found nothing too close"
    P.postcondition(f, _gen, holds, seeds=range(2))


def test_upside_down_ground_fails(work):
    def break_it(x):
        sch = x["sch"]
        text = Path(sch).read_text(encoding="utf-8")
        new, n = re.subn(r'(\(lib_id "power:(?:GND|Earth)"\)\s*\(at [-\d.]+ [-\d.]+ )0\)', r"\g<1>180)", text, count=1)
        assert n == 1
        Path(sch).write_text(new, encoding="utf-8")
    P.catches(_clean_of("power_sideways"), _case(work), break_it=break_it, named=lambda x: ["GND"],
              seeds=range(2))


def test_check_board_fails_on_text_overlap(work):
    """check_board's drawing section treats overlapping text as a failure, not a warning."""
    def check(x):
        res = check_board(str(x["sch"]), skip=["erc", "voltages", "design", "worst_case", "pcb"])
        sec = res["sections"]["drawing"]
        assert sec["passed"], sec["failures"]

    def break_it(x):
        cap = next(r for r in R.body_boxes(x["sch"]) if r.startswith("C"))
        _move_field_onto(x["sch"], cap, "Value", "U1", "Reference")
        x["bad"] = cap
    P.catches(check, _case(work), break_it=break_it, named=lambda x: [x["bad"]], seeds=range(2))


# ----------------------------------------------------------------------------- style config
def test_ground_symbol_follows_the_project_style(work):
    """set_schematic_style picks the ground graphic every tool draws; the net stays GND either way.
    Mistakes: a tool ignoring the config (hard-coded symbol), the setting renaming the net."""
    from kicad_mcp.sch import style as ST
    from kicad_mcp.checks.check_voltages import _kicad_netlist

    def f(c):
        _n[0] += 1
        sch = create_project(str(work / f"g{_n[0]}"), "brd")["schematic"]
        ST.set_schematic_style(sch, {"ground_symbol": c["g"]})
        SC.add_symbol(sch, "Device:R", 101.6, 101.6, ref="R1", value="10k")
        SC.connect_power(sch, "R1.2", "GND")
        SC.connect_power(sch, "R1.1", "+3V3")
        libs = re.findall(r'\(lib_id "(power:[^"]+)"\)', Path(sch).read_text(encoding="utf-8"))
        nets = _kicad_netlist(sch, Path(sch).parent)[1]
        return libs, nets

    def holds(c, out):
        libs, nets = out
        want = ST.ground_lib_id(c["g"])
        assert want in libs, f"style {c['g']!r}: drew {libs}, not {want}"
        assert any(("R1", "2") == (r, p) for r, p, _ in nets.get("GND", [])), f"R1.2 not on GND: {nets}"
    P.postcondition(f, lambda rng: {"g": rng.choice(["earth", "gnd", "gndref"])}, holds, seeds=range(3))


def test_explicit_argument_beats_the_style(work):
    from kicad_mcp.sch import style as ST

    def f(c):
        _n[0] += 1
        sch = create_project(str(work / f"e{_n[0]}"), "brd")["schematic"]
        ST.set_schematic_style(sch, {"ground_symbol": "earth"})
        SC.add_symbol(sch, "Device:R", 101.6, 101.6, ref="R1", value="10k")
        SC.connect_power(sch, "R1.2", "GND", ground_symbol="gnd")
        return re.findall(r'\(lib_id "(power:[^"]+)"\)', Path(sch).read_text(encoding="utf-8"))
    P.postcondition(f, lambda rng: {}, lambda c, libs: "power:GND" in libs and "power:Earth" not in libs
                    or (_ for _ in ()).throw(AssertionError(libs)), seeds=range(1))


def test_bad_style_refused_before_writing(work):
    """A bad setting is refused with ValueError and the file is left as it was."""
    from kicad_mcp.sch import style as ST
    _n[0] += 1
    sch = create_project(str(work / f"s{_n[0]}"), "brd")["schematic"]
    ST.set_schematic_style(sch, {"clearance": 7.62})
    f = Path(sch).parent / ST.FILE
    before = f.read_text(encoding="utf-8")
    bad = [{"clearance": -1}, {"clearance": float("nan")}, {"clearance": True}, {"ground_symbol": "lolwut"},
           {"ground_symbol": ""}, {"nope": 1}, {}, {"min_clearance": 1e9}, {"clearance": 2.54, "nope": 1}]

    def f_(c):
        return ST.set_schematic_style(sch, c)
    P.never_crashes(f_, lambda rng: rng.choice(bad), allowed=(ValueError,), seeds=range(12))
    for c in bad:
        try:
            ST.set_schematic_style(sch, c)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted {c}")
    assert f.read_text(encoding="utf-8") == before, "a refused setting still changed the file"
    assert ST.load(sch)["clearance"] == 7.62


# ----------------------------------------------------------------------------- signal flow
def _chain(work, xs, wired=False):
    """Inverters U1 -> U2 -> ... (each output into the next input), U_i placed at xs[i]; nets by
    local label (wired=False) or drawn wire runs (wired=True)."""
    _n[0] += 1
    sch = create_project(str(work / f"f{_n[0]}"), "brd")["schematic"]
    for i, x in enumerate(xs):
        SC.add_symbol(sch, "74xGxx:74LVC1G04", x, 101.6 + (i % 2) * 25.4, ref=f"U{i + 1}")
    for i in range(len(xs) - 1):
        SC.label_pin(sch, f"U{i + 1}.4", f"S{i}")
        SC.label_pin(sch, f"U{i + 2}.2", f"S{i}")
    return sch


def _flow_issues(sch, **kw):
    return _kinds(sch, "flow_backwards", **kw)


def test_backward_signal_flow_fails(work):
    """A chain drawn left to right passes; the same chain drawn right to left (each driver right of
    what it drives) fails, naming a part. Mistake: a check that ignores which pin drives."""
    def gen(rng):
        n = rng.randint(4, 6)
        step = rng.choice([45.72, 50.8])
        return {"n": n, "step": step, "sch": _chain(work, [40.64 + i * step for i in range(n)])}

    def break_it(x):
        x["sch"] = _chain(work, [40.64 + (x["n"] - 1 - i) * x["step"] for i in range(x["n"])])
    P.catches(lambda x: (not _flow_issues(x["sch"])) or (_ for _ in ()).throw(
        AssertionError("; ".join(i["what"] for i in _flow_issues(x["sch"])))), gen, break_it=break_it,
        named=lambda x: ["U1"], seeds=range(3))


def test_mostly_forward_flow_passes(work):
    """One backward hop in a long forward chain is 'most cases': it passes at the default share.
    Mistake: demanding every single net flow forward (real sheets have feedback paths)."""
    def f(c):
        xs = [40.64 + i * 45.72 for i in range(c["n"])]
        xs[c["swap"]], xs[c["swap"] + 1] = xs[c["swap"] + 1], xs[c["swap"]]
        return _flow_issues(_chain(work, xs))
    P.postcondition(f, lambda rng: {"n": 6, "swap": rng.randint(1, 3)},
                    lambda c, out: not out or (_ for _ in ()).throw(AssertionError(out)), seeds=range(2))


def test_flow_direction_is_a_style_setting(work):
    """flow 'right_to_left' accepts the mirrored chain and rejects the normal one; 'none' accepts both."""
    from kicad_mcp.sch import style as ST

    def f(c):
        fwd = _chain(work, [40.64 + i * 45.72 for i in range(5)])
        back = _chain(work, [40.64 + (4 - i) * 45.72 for i in range(5)])
        out = {}
        for name, sch in (("fwd", fwd), ("back", back)):
            ST.set_schematic_style(sch, {"flow": c["flow"]})
            out[name] = bool(_flow_issues(sch))
        return out

    def holds(c, out):
        want = {"left_to_right": {"fwd": False, "back": True}, "right_to_left": {"fwd": True, "back": False},
                "none": {"fwd": False, "back": False}}[c["flow"]]
        assert out == want, f"flow {c['flow']}: failed = {out}, want {want}"
    P.postcondition(f, lambda rng: {"flow": rng.choice(["left_to_right", "right_to_left", "none"])}, holds,
                    seeds=range(4))


# ----------------------------------------------------------------------------- power flows down
def _cap_case(work):
    def gen(rng):
        _n[0] += 1
        sch = create_project(str(work / f"p{_n[0]}"), "brd")["schematic"]
        x, y = rng.choice([76.2, 101.6, 127.0]), rng.choice([76.2, 101.6])
        SC.add_symbol(sch, "Device:C", x, y, ref="C1", value="100n")
        SC.connect_power(sch, "C1.1", rng.choice(RAILS))
        SC.connect_power(sch, "C1.2", "GND")
        return {"sch": sch, "x": x, "y": y}
    return gen


def test_supply_below_its_cap_fails(work):
    """A decap drawn the normal way (supply arrow above, ground below) passes. The same cap fed from a
    supply symbol below its top (the rail runs up to the cap, then down through it) fails, naming the
    cap. Mistake: a layout that hangs the arrow off a low pin and wires up to the cap bank."""
    def break_it(x):
        sch = x["sch"]
        top = SC._pin_xy(SC.Sch(sch), "C1.1")
        bot = SC._pin_xy(SC.Sch(sch), "C1.2")
        text = Path(sch).read_text(encoding="utf-8")
        m = re.search(r'\(lib_id "power:\+[^"]+"\)\s*\(at ([-\d.]+) ([-\d.]+) 0\)', text)
        assert m, "setup: no supply symbol"
        nx, ny = round(top["x_mm"] + 5.08, 2), round(bot["y_mm"] + 2.54, 2)
        text = text[:m.start(1)] + f"{nx} {ny}" + text[m.end(2):]
        Path(sch).write_text(text, encoding="utf-8")
        # the old stub up from C1.1 now ends in the air: run it across and down to the moved arrow
        SC.add_wire(sch, [[top["x_mm"], top["y_mm"]], [nx, top["y_mm"]], [nx, ny]])
    P.catches(_clean_of("power_upside_down"), _cap_case(work), break_it=break_it, named=lambda x: ["C1"],
              seeds=range(3))


def test_cap_drawn_ground_up_fails(work):
    """A decap with its ground on top (ground symbol at the upper pin, supply at the lower) fails:
    power flows down the page. Mistake: a cap wired the wrong way round."""
    def break_it(x):
        sch = x["sch"]
        text = Path(sch).read_text(encoding="utf-8")
        at = re.compile(r'(\(lib_id "power:[^"]+"\)\s*\(at )([-\d.]+ [-\d.]+)( \d+\))')
        ms = list(at.finditer(text))
        assert len(ms) == 2, "setup: two power symbols"
        a, b = ms  # swap where the two symbols stand; each keeps its own direction
        text = (text[:a.start(2)] + b.group(2) + text[a.end(2):b.start(2)] + a.group(2) + text[b.end(2):])
        Path(sch).write_text(text, encoding="utf-8")
    P.catches(_clean_of("power_upside_down"), _cap_case(work), break_it=break_it, named=lambda x: ["C1"],
              seeds=range(2))


def test_cap_on_its_side_fails(work):
    """A decap lying on its side (supply and ground pins level) fails: the cap stands upright."""
    def break_it(x):
        _n[0] += 1
        sch = create_project(str(work / f"q{_n[0]}"), "brd")["schematic"]
        SC.add_symbol(sch, "Device:C", x["x"], x["y"], ref="C1", value="100n", rotation_deg=90)
        SC.connect_power(sch, "C1.1", "+3V3")
        SC.connect_power(sch, "C1.2", "GND")
        x["sch"] = sch
    P.catches(_clean_of("power_upside_down"), _cap_case(work), break_it=break_it, named=lambda x: ["C1"],
              seeds=range(2))


def test_decouple_draws_power_downward(work):
    """decouple on any chip's supply pin, side- or top-facing, leaves no power_upside_down."""
    def holds(x, bad):
        assert not bad, [i["what"] for i in bad]
    P.postcondition(lambda x: _kinds(x["sch"], "power_upside_down"), _case(work), holds=holds, seeds=range(6))


# ----------------------------------------------------------------------------- wires do not cross
def _cross_case(work):
    """R1 -> R2 wired straight across; R3 above and R4 below the middle of that wire, not joined."""
    def gen(rng):
        _n[0] += 1
        sch = create_project(str(work / f"x{_n[0]}"), "brd")["schematic"]
        x, y = rng.choice([76.2, 101.6, 127.0]), rng.choice([76.2, 101.6])
        SC.add_symbol(sch, "Device:R", x, y, ref="R1", value="1k", rotation_deg=90)
        SC.add_symbol(sch, "Device:R", x + 20.32, y, ref="R2", value="1k", rotation_deg=90)
        SC.add_symbol(sch, "Device:R", x + 10.16, y - 15.24, ref="R3", value="1k")
        SC.add_symbol(sch, "Device:R", x + 10.16, y + 15.24, ref="R4", value="1k")
        s = SC.Sch(sch)
        a, b = sorted((SC._pin_xy(s, "R1.1"), SC._pin_xy(s, "R1.2")), key=lambda q: q["x_mm"])
        c, d = sorted((SC._pin_xy(s, "R2.1"), SC._pin_xy(s, "R2.2")), key=lambda q: q["x_mm"])
        SC.add_wire(sch, [[b["x_mm"], b["y_mm"]], [c["x_mm"], c["y_mm"]]])
        from kicad_mcp.sch import style as ST
        ST.set_schematic_style(sch, {"max_crossings": 0})  # the default allows a few; these sheets allow none
        return {"sch": sch, "left": b["pin"], "right": c["pin"]}
    return gen


def _cross_it(x):
    """Wire R3's lower pin straight down to R4's upper pin, across the R1-R2 wire."""
    sch = x["sch"]
    s = SC.Sch(sch)
    up = max((SC._pin_xy(s, "R3.1"), SC._pin_xy(s, "R3.2")), key=lambda q: q["y_mm"])
    dn = min((SC._pin_xy(s, "R4.1"), SC._pin_xy(s, "R4.2")), key=lambda q: q["y_mm"])
    SC.add_wire(sch, [[up["x_mm"], up["y_mm"]], [dn["x_mm"], dn["y_mm"]]])
    x["bad"] = up["pin"]


def test_wires_crossing_fail(work):
    """Two different wires crossing at right angles fail, naming a pin on each. Mistake: a layout
    that routes one net straight across another when it could go round or be placed apart."""
    P.catches(_clean_of("wires_cross"), _cross_case(work), break_it=_cross_it,
              named=lambda x: [x["bad"], x["left"]], seeds=range(3))


def test_wires_joined_at_a_tee_do_not_count(work):
    """A wire ending on another (a T: one net, joined) is not a crossing."""
    def tee(x):
        sch = x["sch"]
        s = SC.Sch(sch)
        up = max((SC._pin_xy(s, "R3.1"), SC._pin_xy(s, "R3.2")), key=lambda q: q["y_mm"])
        left = SC._pin_xy(s, x["left"])
        SC.add_wire(sch, [[up["x_mm"], up["y_mm"]], [up["x_mm"], left["y_mm"]]])
        return _kinds(sch, "wires_cross")

    def holds(x, bad):
        assert not bad, [i["what"] for i in bad]
    P.postcondition(tee, _cross_case(work), holds=holds, seeds=range(2))


def test_max_crossings_is_a_style_setting(work):
    """With max_crossings 1 in the project style, one crossing passes; 0 fails it.
    Bad values (negative, a fraction, true) are refused before anything is written."""
    from kicad_mcp.sch import style as ST

    def f(x):
        _cross_it(x)
        before = _kinds(x["sch"], "wires_cross")
        ST.set_schematic_style(x["sch"], {"max_crossings": 1})
        return before, _kinds(x["sch"], "wires_cross")

    def holds(x, out):
        before, after = out
        assert before and not after, (before, after)
        for v in (-1, 1.5, True, "2"):
            try:
                ST.set_schematic_style(x["sch"], {"max_crossings": v})
            except ValueError:
                continue
            raise AssertionError(f"max_crossings {v!r} was accepted")
        assert ST.load(x["sch"])["max_crossings"] == 1
    P.postcondition(f, _cross_case(work), holds=holds, seeds=range(2))


def test_a_setting_changed_within_one_tick_of_the_clock_counts(work):
    """Windows gives two quick writes the same time (15 ms ticks). The style read before must not answer for the new one."""
    import os

    from kicad_mcp.sch import style as ST
    sch = str(work / "t.kicad_sch")
    Path(sch).write_text("", encoding="utf-8")
    for n in (1, 2):
        ST.set_schematic_style(sch, {"max_crossings": n})
        os.utime(work / ST.FILE, ns=(10**18, 10**18))
        assert ST.load(sch)["max_crossings"] == n


def _entry_case(work, jx, hx):
    """A 5 V input connector J1 at x=jx feeding an AMS1117, whose 3.3 V output runs to a header J2 at
    x=hx; every pin joined by power symbols."""
    _n[0] += 1
    sch = create_project(str(work / f"e{_n[0]}"), "brd")["schematic"]
    SC.add_symbol(sch, "Regulator_Linear:AMS1117-3.3", 127.0, 101.6, ref="U1", value="AMS1117-3.3")
    for ref, x in (("J1", jx), ("J2", hx)):
        SC.add_symbol(sch, "Connector:Conn_01x02_Pin", x, 101.6, ref=ref, value="Conn")
    for pin, net in (("J1.1", "+5V"), ("J1.2", "GND"), ("U1.3", "+5V"), ("U1.1", "GND"), ("U1.2", "+3V3"),
                     ("J2.1", "+3V3"), ("J2.2", "GND")):
        SC.connect_power(sch, pin, net)
    return sch


def test_power_enters_where_the_flow_starts(work):
    """The 5 V input connector drawn left of the regulator passes, and the 3.3 V header may sit
    anywhere (the regulator makes that rail); the input connector drawn on the right fails, naming
    J1 and +5V; flow 'none' leaves it unjudged; flow 'right_to_left' turns the verdicts round.
    Mistake: treating every connector on a rail as where power enters, or ignoring the flow."""
    from kicad_mcp.sch import style as ST
    good = _entry_case(work, 50.8, 203.2)
    assert not _kinds(good, "power_entry_late")
    bad = _entry_case(work, 203.2, 50.8)
    (i,) = _kinds(bad, "power_entry_late")
    assert i["what"].startswith("J1 brings +5V") and "left to right" in i["what"], i
    ST.set_schematic_style(bad, {"flow": "none"})
    assert not _kinds(bad, "power_entry_late")
    ST.set_schematic_style(bad, {"flow": "right_to_left"})
    assert not _kinds(bad, "power_entry_late")
    ST.set_schematic_style(good, {"flow": "right_to_left"})
    assert [x["what"][:13] for x in _kinds(good, "power_entry_late")] == ["J1 brings +5V"]


def test_a_rail_made_on_the_board_does_not_enter_it(work):
    """A buck's 5 V output runs to a connector on the right: the rail comes out of the inductor, not in at the connector. Nor does a rail that
    enters on the left and goes on to a second connector, a motor's. Catches: 'J2 brings +5V onto the board' for both; a rail that really
    comes in on the right is still named."""
    _n[0] += 1
    sch = create_project(str(work / f"b{_n[0]}"), "brd")["schematic"]
    SC.add_symbol(sch, "Regulator_Switching:LM2596S-5", 101.6, 101.6, ref="U1", value="LM2596S-5")
    SC.add_symbol(sch, "Device:L", 139.7, 101.6, ref="L1", value="33u")
    for ref, x in (("J1", 50.8), ("J2", 203.2), ("J3", 190.5), ("J4", 215.9)):
        SC.add_symbol(sch, "Connector:Conn_01x02_Pin", x, 101.6, ref=ref, value="Conn")
    for pin, net in (("J1.1", "+12V"), ("U1.1", "+12V"), ("U1.4", "+5V"), ("L1.2", "+5V"), ("J2.1", "+5V"), ("J3.1", "+12V"), ("J4.1", "+3V3"),
                     *((p, "GND") for p in ("J1.2", "U1.3", "U1.5", "J2.2", "J3.2", "J4.2"))):
        SC.connect_power(sch, pin, net)
    SC.label_pin(sch, "U1.2", "SW")
    SC.label_pin(sch, "L1.1", "SW")
    assert [i["what"][:14] for i in _kinds(sch, "power_entry_late")] == ["J4 brings +3V3"]


def test_looks_fail_the_drawing_and_not_the_board(work):
    """Text on text says nothing about whether the board works. Catches: the whole verdict failed by a sheet's looks, and the opposite: looks no
    longer named, or a wire through a part, which reads as another circuit, counted as looks."""
    from kicad_mcp.checks import design_check as D
    skip = [s for s in D._SECTIONS if s not in ("erc", "drawing")]

    def run(kind):
        found = {"passed": False, "issues": [{"kind": k, "sheet": "a", "what": f"what {k} is about"} for k in kind]} if kind else {"passed": True, "issues": []}
        old, SD.check_drawing = SD.check_drawing, lambda path: found
        try:
            return D.check_board(sch, {}, skip=skip)
        finally:
            SD.check_drawing = old
    from kicad_mcp.sch import sch_drawing_check as SD
    sch = _entry_case(work, 50.8, 203.2)
    erc = run([])["sections"]["erc"]["failures"]
    looks, wrong = run(["text_overlap", "power_entry_late"]), run(["text_overlap", "wire_through_part"])
    assert looks["sections"]["drawing"]["passed"] is False and len(looks["looks"]) == 2 and "2 rules of looks" in looks["why"], looks
    assert looks["failures"] == [f"erc: {f}" for f in erc] and looks["passed"] is (False if erc else None), looks
    assert wrong["passed"] is False and "looks" not in wrong and "drawing: wire_through_part: what wire_through_part is about" in wrong["failures"], wrong

"""Every unit placed under one reference is one part to KiCad, and every bus member fanned out on
both sides of a bus reaches the other side: kicad-cli's netlist shows one component per reference
with each placed unit's pins, a pin labelled on unit 3 joins the net it was labelled with, and a
member pin on the parent sheet shares a net with the same member's pin inside a sub-sheet only
when a bus actually links the sheet pin to the fan-out.

Before this, add_symbol refused a second unit of 'U1' (reference already used), reported the first
unit's pins for any unit, and listed both De Morgan body styles' pins of a 74HC00 gate. Buses carry
nets between sheets, so a bus drawn one grid off would leave a whole data bus silently open; the
control case (no bus) proves the test can tell.
"""
from __future__ import annotations

import itertools
import json
import math
from pathlib import Path

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.sch import sch_units_buses
from kicad_mcp.sch import schematic as SC
from kicad_mcp.sch import hierarchy as H
from kicad_mcp.checks.cli_tools import run_erc
from kicad_mcp.design.project import create_project
from kicad_mcp.design.sync import get_netlist

M = sch_units_buses
ALLOWED = (ValueError, KeyError, FileNotFoundError)
PARTS = ["Amplifier_Operational:LM324", "Amplifier_Operational:LM358", "74xx:74HC00", "74xx:74HC04", "Device:R"]
# ERC findings that would mean KiCad sees the units as different parts, or the bus as broken
BAD_ERC = {"duplicate_reference", "unit_value_mismatch", "different_unit_footprint", "different_unit_net",
           "bus_entry_needed", "bus_to_net_conflict", "bus_to_bus_conflict", "net_not_bus_member",
           "bus_definition_conflict", "label_dangling", "wire_dangling", "endpoint_off_grid",
           "multiple_net_names", "hier_label_mismatch", "pin_not_driven_mismatch"}
_n = itertools.count()


def _fresh(work):
    return create_project(str(work / f"c{next(_n)}"), "t")["schematic"]


def _net_of(nl) -> dict:
    return {p: n["name"] for n in nl["nets"] for p in n["pins"]}


def _erc_types(sch) -> set:
    return {d["type"] for d in run_erc(sch, max_items=500)["details"]}


# ----------------------------------------------------------------------------- units
def _gen_units(rng):
    """A part, a random subset of its units in random order (sometimes all, sometimes one), placed
    in one call or unit by unit through add_symbol(ref=...), with an explicit or automatic ref."""
    lib = rng.choice(PARTS)
    n = M.list_symbol_units(lib)["unit_count"]
    units = list(range(1, n + 1))
    rng.shuffle(units)
    units = units[:rng.randint(1, n)] if rng.random() < 0.5 else units
    return {"lib": lib, "units": units, "ref": rng.choice([None, "U7", "IC3"]),
            "one_call": rng.random() < 0.5, "direction": rng.choice(["right", "down"])}


def test_units_are_one_part(work):
    def f(case):
        sch = _fresh(work)
        if case["one_call"]:
            out = M.add_symbol_units(sch, case["lib"], 50.8, 50.8, ref=case["ref"], units=case["units"],
                                     direction=case["direction"])
            ref = out["ref"]
        else:
            ref = case["ref"]
            for i, u in enumerate(case["units"]):
                ref = SC.add_symbol(sch, case["lib"], 50.8 + 25.4 * i, 50.8, ref=ref, unit=u)["ref"]
        # label the first pin of every placed unit onto its own net, and put a resistor on that net
        nets = {}
        for u in case["units"]:
            pins = [p for p in M.get_unit_pins(sch, ref) if p["unit"] == u]
            if pins:
                net = f"N_{u}"
                M.label_unit_pin(sch, pins[0]["pin"], net)
                r = SC.add_symbol(sch, "Device:R", 25.4 + 7.62 * u, 152.4)
                SC.label_pin(sch, f"{r['ref']}.1", net)
                nets[pins[0]["pin"]] = f"{r['ref']}.1"
        return sch, ref, nets, get_netlist(sch), _erc_types(sch)

    def holds(case, out):
        sch, ref, nets, nl, erc = out
        info = M.list_symbol_units(schematic_path=sch, ref=ref)
        assert info["placed_units"] == sorted(case["units"]), info["placed_units"]
        assert [c["ref"] for c in nl["components"]].count(ref) == 1, nl["components"]
        listed = [p["pin"] for p in M.get_unit_pins(sch, ref)]
        assert len(listed) == len(set(listed)), f"pins listed twice (De Morgan body style?): {sorted(listed)}"
        want = set(listed)
        lib_pins = {f"{ref}.{p['number']}" for u in info["units"] if u["unit"] in case["units"] for p in u["pins"]}
        assert want == lib_pins, (want ^ lib_pins)
        got = {p for n in nl["nets"] for p in n["pins"] if p.rsplit(".", 1)[0] == ref}
        assert got == want, f"netlist pins differ: {got ^ want}"
        where = _net_of(nl)
        for upin, rpin in nets.items():
            assert where[upin] == where[rpin], f"{upin} on {where[upin]}, {rpin} on {where[rpin]}"
        assert not (erc & BAD_ERC), erc & BAD_ERC

    P.postcondition(f, _gen_units, holds, seeds=range(8))  # seed 7: 74HC00 (De Morgan)


# ----------------------------------------------------------------------------- bus names
def _gen_bus_name(rng):
    kind = rng.choice(["vec", "grp", "named", "mixed"])
    if kind == "vec":
        a = rng.randint(0, 40)
        b = a if rng.random() < 0.15 else rng.randint(0, 40)
        pre = rng.choice(["D", "ADDR_", "x"])
        return f"{pre}[{a}..{b}]", [f"{pre}{i}" for i in (range(a, b + 1) if a <= b else range(a, b - 1, -1))]
    names = rng.sample(["SDA", "SCL", "MOSI", "MISO", "CLK", "CS", "RX", "TX"], rng.randint(1, 5))
    if kind == "grp":
        return "{" + " ".join(names) + "}", names
    if kind == "named":
        return "BUS{" + " ".join(names) + "}", [f"BUS.{n}" for n in names]
    return "{A[0..2] " + " ".join(names) + "}", ["A0", "A1", "A2"] + names


def test_bus_label_round_trip(project):
    """A bus label written to the file reads back with the same text and members. A one-member
    vector 'D[5..5]' is refused: KiCad does not treat it as a bus (ERC net_not_bus_member and the
    members stay unconnected across sheets; found by the cross-sheet test, seed 2)."""
    sch = project["schematic"]

    def enc(case):
        text, members = case
        if len(members) == 1 and "[" in text and "{" not in text:
            try:
                M.add_bus_label(sch, text, 25.4, 25.4)
            except ValueError:
                return case
            raise AssertionError(f"one-member vector {text!r} was accepted")
        out = M.add_bus_label(sch, text, 25.4, 25.4 + 2.54 * next(_n))
        assert out["members"] == members, out["members"]
        last = M.list_buses(sch)["bus_labels"][-1]
        return last["text"], last["members"]

    P.round_trip(enc, lambda x: x, _gen_bus_name, seeds=range(40))


# ----------------------------------------------------------------------------- bus connectivity
def _gen_hier_bus(rng):
    text, members = _gen_bus_name(rng)
    if len(members) == 1 and "{" not in text:
        return P.SKIP  # one-member vector: refused, see test_bus_label_round_trip
    if len(members) > 6:  # keep each case quick: a vector of at most 6 bits
        a = rng.randint(0, 9)
        text, members = f"D[{a}..{a + 5}]", [f"D{i}" for i in range(a, a + 6)]
    sub = members if rng.random() < 0.7 else rng.sample(members, rng.randint(1, len(members)))
    return {"bus": text, "members": sub, "side": rng.choice(list(M._SIDES)),
            "child_side": rng.choice(list(M._SIDES)), "with_bus": rng.random() < 0.8,
            "pitch": rng.choice([2.54, 5.08])}


def test_bus_connects_members_across_sheets(work):
    def f(case):
        sch = _fresh(work)
        bus, mem = case["bus"], case["members"]
        child = H.add_sheet(sch, "Sub", 152.4, 50.8, 30.48, 20.32)["file"]
        sp = H.add_sheet_pin(sch, "Sub", bus)
        cp = [SC.add_symbol(child, "Device:R", 101.6 + 7.62 * i, 152.4)["ref"] + ".1" for i in range(len(mem))]
        pp = [SC.add_symbol(sch, "Device:R", 25.4 + 7.62 * i, 165.1)["ref"] + ".1" for i in range(len(mem))]
        lx, ly = sp["child_label_at"]  # hierarchical label inside the sub-sheet
        cs = (lx + 25.4, ly + 25.4)
        M.add_bus(child, [[lx, ly], [cs[0], ly], list(cs)])
        M.add_bus_fanout(child, bus, *cs, side=case["child_side"], members=mem, pins=cp, label_bus=False,
                         pitch_mm=case["pitch"])
        x, y = sp["at"]  # sheet pin on the parent
        ps = (x - 76.2, y + 25.4)
        if case["with_bus"]:
            M.add_bus(sch, [[x, y], [ps[0], y], list(ps)])
        M.add_bus_fanout(sch, bus, *ps, side=case["side"], members=mem, pins=pp, label_bus=False,
                         pitch_mm=case["pitch"])
        apart = []
        for s in (sch, child):      # a name that is no member of the bus stays with its own sheet
            apart.append(SC.add_symbol(s, "Device:R", 25.4, 114.3)["ref"] + ".1")
            SC.label_pin(s, apart[-1], "NO_MEMBER")
        return list(zip(mem, pp, cp)), apart, get_netlist(sch), (_erc_types(sch) if case["with_bus"] else set())

    def holds(case, out):
        pairs, apart, nl, erc = out
        where = _net_of(nl)
        # KiCad joins a label to the member of its name on a bus pin of the same sheet, with the bus drawn or not
        for m, a, b in pairs:
            assert where[a] == where[b], f"{m}: parent {a} on {where[a]}, child {b} on {where[b]}"
            assert where[a].rsplit("/", 1)[-1] == m, (m, where[a])
        assert where[apart[0]] != where[apart[1]], apart
        assert not (erc & BAD_ERC), erc & BAD_ERC
        assert erc <= {"pin_not_connected", "isolated_pin_label"}, erc      # NO_MEMBER is on one pin a sheet

    P.postcondition(f, _gen_hier_bus, holds, seeds=range(5))


def test_a_list_of_bus_members_named_in_the_project_joins_them_across_sheets(work):
    """KiCad 10 keeps such names in the .kicad_pro. Read without that file the members are other nets, and every change that is judged
    by the project's nets is judged by wrong ones."""
    from kicad_mcp.sch.project_nets import project_nets
    sch = _fresh(work)
    pro = Path(sch).with_suffix(".kicad_pro")
    d = json.loads(pro.read_text(encoding="utf-8"))
    d.setdefault("schematic", {})["bus_aliases"] = {"PAIR": ["SDA", "SCL"]}
    pro.write_text(json.dumps(d), encoding="utf-8")
    child = H.add_sheet(sch, "Sub", 152.4, 50.8, 30.48, 20.32)["file"]
    pin = H.add_sheet_pin(sch, "Sub", "{PAIR}")
    (lx, ly), (x, y), ends = pin["child_label_at"], pin["at"], []
    for s, start, way in ((child, (lx, ly), 25.4), (sch, (x, y), -50.8)):
        at = (start[0] + way, start[1] + 25.4)
        M.add_bus(s, [list(start), [at[0], start[1]], list(at)])
        ends.append([SC.add_symbol(s, "Device:R", 50.8 + 12.7 * i, 165.1)["ref"] + ".1" for i in (0, 1)])
        M.add_bus_fanout(s, "{PAIR}", *at, members=["SDA", "SCL"], pins=ends[-1], label_bus=False)
    want = {frozenset(pair) for pair in zip(*ends)}
    assert want <= set(project_nets(sch).values())
    assert want <= {frozenset(n["pins"]) for n in get_netlist(sch)["nets"]}


# ----------------------------------------------------------------------------- hostile input
_HOSTILE_NUM = [0, -1, 1e9, float("nan"), float("inf"), "12", None, [], True, 2.5, -2.54, 2000.01]
_HOSTILE_STR = ["", " ", "D[0..7", "D[7..0]", "{", "{}", "{A {B}}", "D[0..99999]", "U1", "U1.99", "R1.1",
                "x\ny", "é[0..1]", "{SDA,SCL}", "I2C{SDA SCL}", 5, None, "Device:R", "NoLib:X", "nolibid"]


def _gen_hostile(rng):
    def num():
        return rng.choice(_HOSTILE_NUM + [rng.uniform(-300, 300)])

    def s():
        return rng.choice(_HOSTILE_STR)

    tool = rng.choice(["add_bus", "add_bus_entry", "add_bus_label", "add_bus_fanout", "add_symbol_units",
                       "list_symbol_units", "label_unit_pin", "get_unit_pins", "add_symbol"])
    args = {
        "add_bus": lambda: {"points_mm": rng.choice([[], [[0, 0]], [[0, 0], [0, 0]], [[num(), num()], [num(), num()]],
                                                     [[1, 2, 3], [4]], "xy", None])},
        "add_bus_entry": lambda: {"x_mm": num(), "y_mm": num(), "dx_mm": num(), "dy_mm": num()},
        "add_bus_label": lambda: {"text": s(), "x_mm": num(), "y_mm": num(), "rotation_deg": num(),
                                  "kind": rng.choice(["local", "global", "hierarchical", "power", None])},
        "add_bus_fanout": lambda: {"bus": s(), "x_mm": num(), "y_mm": num(),
                                   "side": rng.choice(["right", "left", "up", "down", "diag", None]),
                                   "pitch_mm": num(), "wire_mm": num(),
                                   "members": rng.choice([None, [], ["D0"], ["D0", "D0"], ["Z9"], "D0", [5]]),
                                   "pins": rng.choice([None, [], ["U1.1"], ["R1.1"], ["nope"], "U1.1"]),
                                   "label_kind": rng.choice(["local", "global", "weird"])},
        "add_symbol_units": lambda: {"lib_id": rng.choice(PARTS + ["NoLib:X", "nolibid", None]), "x_mm": num(),
                                     "y_mm": num(), "ref": rng.choice([None, "U1", "R1", "", "U?"]),
                                     "units": rng.choice([None, [], [0], [1, 1], [9], [2, 1], ["1"], [True], 3]),
                                     "spacing_mm": num(), "direction": rng.choice(["right", "down", "left"])},
        "list_symbol_units": lambda: rng.choice([{"lib_id": s()}, {"ref": s()}, {"ref": "U1", "with_sch": True},
                                                 {"lib_id": rng.choice(PARTS), "ref": "U1", "with_sch": True}]),
        "label_unit_pin": lambda: {"pin": s(), "net": s(), "kind": rng.choice(["local", "global", "x"]),
                                   "stub_mm": num()},
        "get_unit_pins": lambda: {"ref": s()},
        "add_symbol": lambda: {"lib_id": rng.choice(PARTS), "x_mm": 50.8, "y_mm": 50.8,
                               "ref": rng.choice([None, "U1", "R1"]), "unit": num()},
    }[tool]()
    return tool, args


def test_hostile_input_never_crashes(project):
    sch = project["schematic"]
    SC.add_symbol(sch, "Amplifier_Operational:LM324", 101.6, 101.6, ref="U1", unit=1)
    SC.add_symbol(sch, "Device:R", 50.8, 101.6, ref="R1")
    sch_tools = {"add_bus", "add_bus_entry", "add_bus_label", "add_bus_fanout", "add_symbol_units",
                 "label_unit_pin", "get_unit_pins"}

    def f(case):
        tool, args = case
        args = dict(args)
        if tool in sch_tools:
            args["schematic_path"] = sch
        if tool == "add_symbol":
            return SC.add_symbol(sch, **args)
        if args.pop("with_sch", False):
            args["schematic_path"] = sch
        return getattr(M, tool)(**args)

    P.never_crashes(f, _gen_hostile, allowed=ALLOWED, seeds=range(150))
    # whatever was accepted still makes a schematic KiCad reads, with U1 still one part
    nl = get_netlist(sch)
    assert [c["ref"] for c in nl["components"]].count("U1") == 1, nl["components"]
    for b in M.list_buses(sch)["buses"]:
        assert all(math.isfinite(v) for xy in b for v in xy)


def test_every_unit_pin_reachable_by_the_plain_pin_tools(work):
    """label_pin / get_symbol_pins / connect_pins take 'U1.5' whichever unit carries pin 5: the
    pin tools see every placed unit of a part, not only the first one found."""
    def run(c):
        sch = _fresh(work)
        r = M.add_symbol_units(sch, c["lib"], 50.8, 50.8, ref=c["ref"], units=c["units"], direction=c["direction"])
        ref = r.get("ref") or c["ref"]
        want = {p["pin"] for p in M.get_unit_pins(sch, ref)}
        got = {p["pin"] for p in SC.get_symbol_pins(sch, ref)}
        for i, pin in enumerate(sorted(want)):
            SC.label_pin(sch, pin, f"N{i}")
        nets = _net_of(get_netlist(sch))
        return want, got, nets, ref

    def holds(c, out):
        want, got, nets, ref = out
        assert got == want, f"get_symbol_pins misses {sorted(want - got)}"
        miss = [p for p in want if p.replace(".", ":", 1) not in nets and p not in nets]
        assert not miss or all(any(k.endswith(p.split('.')[1]) for k in nets) for p in miss), f"unlabelled {miss}"
        return True

    P.postcondition(run, _gen_units, holds, seeds=range(6))


def test_lint_accepts_bus_labels_on_buses(work):
    """A bus fanned out on both sides with add_bus_fanout gives lint_schematic no floating_label
    or dangling_wire_end findings: labels on a bus and wires on bus entries are attached."""
    from kicad_mcp.sch.schematic_extra import lint_schematic

    def run(c):
        sch = _fresh(work)
        M.add_bus_fanout(sch, c["bus"], 50.8, 50.8, side="left")
        M.add_bus_fanout(sch, c["bus"], 101.6, 50.8, side="right")
        return lint_schematic(sch)

    def holds(c, r):
        issues = r["issues"] if isinstance(r, dict) else r
        bad = [i for i in issues if i["kind"] in ("floating_label", "dangling_wire_end")]
        assert not bad, f"lint flags attached bus items: {bad[:4]}"
        return True

    P.postcondition(run, lambda rng: {"bus": rng.choice(["D[0..3]", "{SDA SCL}", "I2C{SDA SCL}", "A[2..5]"])},
                    holds, seeds=range(8))


def test_reused_sheet_keeps_units_together(work):
    """A multi-unit part in a sheet used twice is two parts, each with all its placed units: the
    second copy renumbers the part once, not each unit to a different reference."""
    def run(c):
        sch = _fresh(work)
        child = H.add_sheet(sch, "Amp", 152.4, 50.8, 30.48, 20.32)["file"]
        r = M.add_symbol_units(child, c["lib"], 50.8, 50.8, units=c["units"])
        for i in range(c["extra"]):  # other parts in the sheet take numbers too
            SC.add_symbol(child, "Device:R", 25.4 + 7.62 * i, 101.6)
        H.add_sheet(sch, "Amp2", 152.4, 101.6, 30.48, 20.32, file=Path(child).name)
        return r["ref"], get_netlist(sch), _erc_types(sch)

    def holds(c, out):
        ref, nl, erc = out
        pre = ref.rstrip("0123456789")
        parts = [x for x in nl["components"] if x["ref"].startswith(pre) and x["ref"][len(pre):].isdigit()]
        assert len(parts) == 2, f"want 2 parts from {ref}, got {[x['ref'] for x in parts]}"
        assert not (erc & BAD_ERC), erc & BAD_ERC
        return True

    P.postcondition(run, lambda rng: {"lib": rng.choice(["Amplifier_Operational:LM358", "74xx:74HC00",
                                                         "Amplifier_Operational:LM324"]),
                                      "units": [1, 2, 3] if rng.random() < 0.5 else [1, 2],
                                      "extra": rng.randint(0, 2)}, holds, seeds=range(5))


def test_a_deleted_part_goes_with_all_its_units(work):
    """A resistor network drawn as four units: "Deleted RN1", and three of them still stood there."""
    root = _fresh(work)
    sub = H.add_sheet(root, "Sub", x_mm=152.4, y_mm=50.8)["file"]
    M.add_symbol_units(root, "Amplifier_Operational:LM324", 50.8, 50.8, ref="U1", units=[1, 2, 5])
    SC.add_symbol(root, "Device:R", 25.4, 127, ref="R1")
    assert SC.delete_symbol(root, "U1") == "Deleted U1 (3 units)"
    assert [s["ref"] for s in SC.list_schematic_symbols(root)] == ["R1"]
    SC.add_symbol(root, "Amplifier_Operational:LM324", 50.8, 50.8, ref="U1")
    SC.add_symbol(sub, "Amplifier_Operational:LM324", 50.8, 50.8, ref="U2", unit=2)
    SC.add_symbol(sub, "Device:R", 25.4, 127, ref="R2")
    Path(sub).write_text(Path(sub).read_text(encoding="utf-8").replace('"U2"', '"U1"'), encoding="utf-8")
    assert SC.delete_symbol(root, "U1") == "Deleted U1; the project still has a U1 on another sheet"
    assert sorted(c["ref"] for c in get_netlist(root)["components"]) == ["R1", "R2", "U1"]

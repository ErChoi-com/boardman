"""name_net gives a wired net a name without changing what connects to what, and reconnect_pin
moves exactly one pin onto another net: every other pin keeps the company it had.

Both edit a drawn schematic, where a wrong cut silently joins or splits nets. So each result is
judged by kicad-cli's own netlist (which pins share a net), never by what the tools report, and
ERC must not gain an error. The sheet has the shapes that broke earlier versions: a wire with a
junction tee in its middle, PWR_FLAGs on every rail, an unnamed net, a pin given by name.
"""
from __future__ import annotations

import atexit
import shutil
import tempfile
from pathlib import Path

import pytest

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.sch import schematic as SC
from kicad_mcp.sch.sch_router import _Model
from kicad_mcp.sch import sch_nets as N
from kicad_mcp.design.project import create_project
from kicad_mcp.sch.netlist import read as _read_netlist

G = 2.54
_RFP = "Resistor_SMD:R_0603_1608Metric"
_BUILT: list[Path] = []
ALLOWED = (ValueError, KeyError, TypeError, FileNotFoundError)


def _template() -> Path:
    """+3V3 - R1 - MID, where MID is one wire from R1.2's bend across to R3 with a junction tee down
    to R2 in its middle; R2, R3 to GND. +3V3 - R4 - (unnamed) - LED D1 - GND. PWR_FLAGs on +3V3,
    GND and the unnamed net. Built once, copied for each case."""
    if _BUILT:
        return _BUILT[0]
    d = Path(tempfile.mkdtemp(prefix="sch_nets_tpl_"))
    p = create_project(str(d), "t")
    sch = p["schematic"]
    for ref, x, y in (("R1", 24, 24), ("R2", 32, 32), ("R3", 40, 32), ("R4", 56, 24)):
        SC.add_symbol(sch, "Device:R", x * G, y * G, ref=ref, value="10k", footprint=_RFP)
    SC.add_symbol(sch, "Device:LED", 56 * G, 36 * G, ref="D1", value="red",
                  footprint="LED_SMD:LED_0603_1608Metric", rotation_deg=90)
    SC.add_wire(sch, [[24 * G, 25.5 * G], [24 * G, 28 * G], [40 * G, 28 * G]])  # one wire past the tee
    SC.add_wire(sch, [[32 * G, 28 * G], [32 * G, 30.5 * G]])
    SC.add_wire(sch, [[40 * G, 28 * G], [40 * G, 30.5 * G]])
    SC.add_junction(sch, 32 * G, 28 * G)
    SC.connect_pins(sch, "R4.2", "D1.2")
    for pin, rail in (("R1.1", "+3V3"), ("R4.1", "+3V3"), ("R2.2", "GND"), ("R3.2", "GND"), ("D1.1", "GND")):
        SC.connect_power(sch, pin, rail)
    for pin in ("R1.1", "R2.2", "R4.2"):
        SC.add_power_flag(sch, pin)
    _BUILT.append(d)
    atexit.register(shutil.rmtree, d, True)
    return d


def _copy(work: Path) -> str:
    d = work / f"c{len(list(work.iterdir()))}"
    shutil.copytree(_template(), d)
    return str(d / "t.kicad_sch")


def _groups(sch: str) -> dict:
    """{(ref, pin): frozenset of every pin on its net}, from kicad-cli."""
    out = {}
    for n in _read_netlist(sch)[1]:
        g = frozenset(n["nodes"])
        for q in g:
            out[q] = g
    return out


def _erc_errors(sch: str) -> list:
    """ERC errors as (type, first item's description)."""
    import json
    from kicad_mcp.checks.cli_tools import run_erc
    rep = json.loads(Path(run_erc(sch)["report"]).read_text(encoding="utf-8"))
    return [(v["type"], v["items"][0]["description"]) for s in rep.get("sheets", []) for v in s.get("violations", [])
            if v.get("severity") == "error"]


def test_template_is_what_the_cases_assume(work):
    """The sheet really has MID across a tee and an unnamed LED net, ERC clean (else every case
    below tests something else)."""
    sch = _copy(work)
    g = _groups(sch)
    assert g[("R1", "2")] == {("R1", "2"), ("R2", "1"), ("R3", "1")}, g[("R1", "2")]
    assert g[("R4", "2")] == {("R4", "2"), ("D1", "2")}
    names = {n["name"] for n in _read_netlist(sch)[1]}
    assert "Net-(D1-A)" in names and any(n.startswith("Net-(R1") or n.startswith("Net-(R2") for n in names), names
    assert _erc_errors(sch) == []


def test_name_net_names_without_rewiring(work):
    """name_net turns a pin-named net into '/<name>' and nothing joins or splits. Fails if the label
    lands on another net's wire or on a point that joins two nets (a merge), or misses the net."""
    def f(case):
        sch = _copy(work)
        before = _groups(sch)
        out = N.name_net(sch, case["pin"], case["name"])
        nets = {n["name"]: frozenset(n["nodes"]) for n in _read_netlist(sch)[1]}
        return before, out, nets, _groups(sch), _erc_errors(sch)

    def holds(case, r):
        before, out, nets, after, errs = r
        assert out["added"], out
        assert before == after, "connectivity changed"
        node = tuple(out["pin"].split("."))
        assert nets.get("/" + case["name"]) == before[node], f"/{case['name']} is not {node}'s net: {sorted(nets)}"
        assert errs == [], errs

    cases = [{"pin": "R2.1", "name": "MID"}, {"pin": "D1.A", "name": "LED_A"}, {"pin": "R4.2", "name": "X1"}]
    for case in cases:  # every case, each on a fresh copy
        holds(case, f(case))


def test_name_net_refuses_what_would_join_or_double(work):
    """Refused, file untouched: a power net (GND, also a net with only a PWR_FLAG is not one), a net
    that already has a label, a name another net has (also in other case), a slash, junk. Fails if
    one of these writes a label (two names on a net, or two nets joined)."""
    sch = _copy(work)
    N.name_net(sch, "R1.2", "MID")
    text = Path(sch).read_text(encoding="utf-8")
    bad = [("R2.2", "G2"), ("R1.1", "P3"), ("R3.1", "OTHER"), ("D1.A", "MID"), ("D1.A", "mid"),
           ("D1.A", "A/B"), ("D1.A", "two words"), ("D1.A", ""), ("R9.1", "X"), ("D1.Q", "X"), (5, "X")]
    for pin, name in bad:
        try:
            N.name_net(sch, pin, name)
        except ALLOWED:
            pass
        else:
            raise AssertionError(f"name_net({pin}, {name!r}) was not refused")
        assert Path(sch).read_text(encoding="utf-8") == text, f"name_net({pin}, {name!r}) wrote the file"
    try:  # two names for one net in one call (R2.1 and R3.1 are both on MID's net)
        N.name_nets(_copy(work), {"R2.1": "AAA", "R3.1": "BBB"})
    except ValueError:
        pass
    else:
        raise AssertionError("name_nets gave one net two names")


def _move_cases():
    return [("R1.2", "NEW"),            # the pin at the tee wire's end: R2, R3 stay joined
            ("R2.1", "+3V3"),           # onto a rail, in a sheet with PWR_FLAGs on every rail
            ("R3.1", "Net-(D1-A)"),     # onto a net KiCad named after a pin
            ("D1.K", "+3V3"),           # a pin given by name
            ("R4.2", "GND"),            # off a net with a PWR_FLAG
            ("R2.2", "MID")]            # onto a net by its bare label name (named first)


def test_reconnect_pin_moves_one_pin_only(work):
    """After reconnect_pin, kicad-cli shows the pin on the target net (with every pin that was on
    it) and every other pin with exactly the pins it had. Fails on a cut that splits the old net,
    a label that joins two nets, or a move to the wrong net. ERC gains no error."""
    def f(case):
        pin, net = case
        sch = _copy(work)
        if net == "MID":
            N.name_net(sch, "R1.2", "MID")
        before = _groups(sch)
        node = tuple(N._pin_number(SC.Sch(sch), pin).split("."))
        names = {n["name"]: frozenset(n["nodes"]) for n in _read_netlist(sch)[1]}
        tgt = next((g for n, g in names.items() if n == net or n.lstrip("/") == net), frozenset())
        out = N.reconnect_pin(sch, pin, net)
        return node, before, tgt, out, _groups(sch), _erc_errors(sch)

    def holds(case, r):
        node, before, tgt, out, after, errs = r
        assert out["changed"], out
        assert after[node] == tgt | {node}, f"{node} is with {sorted(after[node])}, wanted {sorted(tgt | {node})}"
        for q, g in before.items():
            if q != node:
                assert after[q] - {node} == g - {node}, f"{q} was with {sorted(g)}, now {sorted(after[q])}"
        # the one error a move may bring: a pin it leaves alone on the old net is now unconnected
        alone = before[node] - {node}
        ok = {f"Symbol {r} Pin {n} " for r, n in alone} if len(alone) == 1 else set()
        assert all(t == "pin_not_connected" and any(d.startswith(o) for o in ok) for t, d in errs), errs

    cases = _move_cases()
    for case in cases:  # every case, each on a fresh copy
        holds(case, f(case))


def test_a_pin_with_its_label_straight_on_it_is_moved(work):
    """Most foreign sheets set a global or hierarchical label on the pin itself, with no wire: it stayed there, so the pin was on both
    nets, and every such move was refused as "changed other nets"."""
    for kind in ("global", "local"):
        sch = create_project(str(work / kind), "t")["schematic"]
        for i in range(1, 5):
            SC.add_symbol(sch, "Device:R", 50.8 * i, 76.2, ref=f"R{i}", footprint=_RFP)
            x, y = next((p["x_mm"], p["y_mm"]) for p in SC.get_symbol_pins(sch, f"R{i}") if p["pin"] == f"R{i}.1")
            SC.add_label(sch, "AB"[i % 2], x, y, kind=kind)
        before = _groups(sch)
        assert before["R1", "1"] == {("R1", "1"), ("R3", "1")} and before["R2", "1"] == {("R2", "1"), ("R4", "1")}, before
        out = N.reconnect_pin(sch, "R1.1", "A")
        after = _groups(sch)
        assert out["changed"] and after["R1", "1"] == {("R1", "1"), ("R2", "1"), ("R4", "1")} and after["R3", "1"] == {("R3", "1")}, after


def test_reconnect_pin_restores_the_file_when_the_result_is_wrong(work):
    """When attaching the pin goes wrong (simulated: the pin is put on GND instead of a label), the
    netlist check catches it, says so, and leaves the file byte for byte as it was. Fails if the
    check is missing or the file is left half edited."""
    sch = _copy(work)
    text = Path(sch).read_text(encoding="utf-8")
    real = SC.label_pin
    SC.label_pin = lambda path, pin, net, kind="local", stub_mm=2.54: SC.connect_power(path, pin, "GND")
    try:
        N.reconnect_pin(sch, "R1.2", "NEW")
    except RuntimeError as e:
        assert "changed other nets" in str(e), e
    else:
        raise AssertionError("a wrong result was not caught")
    finally:
        SC.label_pin = real
    assert Path(sch).read_text(encoding="utf-8") == text, "file not restored"


def test_reconnect_pin_hostile_arguments(work):
    """Bad pins, bad net names, wrong types: refused with a plain error, never a crash, and the file
    unchanged. Fails on an unhandled exception or a half-made edit."""
    sch = _copy(work)
    text = Path(sch).read_text(encoding="utf-8")
    bad = [("R9.1", "X"), ("R1.7", "X"), ("R1", "X"), ("R1.2", "two words"), ("R1.2", "a/b"), ("R1.2", ""),
           (None, "X"), ("R1.2", 3), ("R1.2", 'x"y'), ("R1.2", "/a/b"), ("R1.2", "a/b"),
           ("R1.2", "FOO/+3V3"), ("R1.2", "/x/GND")]
    P.never_crashes(lambda c: N.reconnect_pin(sch, *c), lambda rng: bad[rng.randrange(len(bad))],
                    allowed=ALLOWED, seeds=range(len(bad) * 2))
    assert Path(sch).read_text(encoding="utf-8") == text
    assert N.reconnect_pin(sch, "R1.1", "+3V3")["changed"] is False  # already there: a no-op, not an edit
    assert Path(sch).read_text(encoding="utf-8") == text


def test_a_new_label_is_drawn_where_its_text_is_clear(work):
    """name_net and name_nets put a label's text where the drawing check finds it on no other
    text, label, part body or wire, also when its first spot is crowded: a long name there would
    reach over D1. Two labels named in one call keep clear of each other too."""
    from kicad_mcp.sch.sch_drawing_check import check_drawing

    def mine(sch, names):
        return [i["what"] for i in check_drawing(sch)["issues"]
                if i["kind"] == "text_overlap" and any(f"label {n} " in i["what"] for n in names)]
    for name in ("LED_A", "A_LONG_NAME_THAT_REACHES_OVER_THE_LED_NEXT_TO_IT"):
        sch = _copy(work)
        N.name_net(sch, "R4.2", name)
        assert mine(sch, [name]) == [], name
    sch = _copy(work)
    names = {"R4.2": "LED_ANODE_SIDE", "R1.2": "MIDDLE_OF_THE_DIVIDER"}
    got = N.name_nets(sch, names)
    assert mine(sch, names.values()) == []
    assert [g for g in got if "overlaps" in g] == [], got      # each found a clear spot, and says so


def test_a_label_with_no_clear_spot_is_drawn_and_said_to_overlap(work):
    """When every point on the net would put the label's text over something, the label still
    goes on (the net is named as asked) and the result says it overlaps, naming the tool that
    tidies it. Catches: the crowded case refused, or drawn over a part with nothing said."""
    real = N.label_claimer
    N.label_claimer = lambda sch: (lambda *a: False)
    try:
        sch = _copy(work)
        got = N.name_net(sch, "R4.2", "LED_A")
    finally:
        N.label_claimer = real
    assert got["added"] and "untangle_labels" in got.get("overlaps", ""), got
    assert "/LED_A" in {n["name"] for n in _read_netlist(sch)[1]}, _read_netlist(sch)[1]



def test_a_renamed_global_net_takes_the_same_sheets_other_labels_along(work):
    """Catches: on a sheet with both a global and a local label of one name, renamed from another sheet or by the global, the local
    one kept the old name, and the net fell in two with nothing said."""
    from kicad_mcp.design.project import create_project
    from kicad_mcp.sch.hierarchy import add_sheet
    from kicad_mcp.sch.sch_project_more import rename_net
    from kicad_mcp.sch.project_nets import project_nets
    root = create_project(str(work / "g"), "g")["schematic"]
    add_sheet(root, "som")
    som = str(Path(root).with_name("som.kicad_sch"))
    for sheet, ref, x in ((root, "R1", 101.6), (som, "R2", 50.8), (som, "R3", 101.6)):
        SC.add_symbol(sheet, "Device:R", x, 127, ref=ref, value="1k")
    SC.label_pin(root, "R1.1", "RX0", kind="global"), SC.label_pin(som, "R2.1", "RX0", kind="global"), SC.label_pin(som, "R3.1", "RX0")
    assert project_nets(root)["RX0"] == {"R1.1", "R2.1", "R3.1"}
    rename_net(root, "RX0", "TX0")
    assert project_nets(root)["TX0"] == {"R1.1", "R2.1", "R3.1"}


def test_a_rail_is_drawn_with_the_symbol_the_design_has_for_it(work):
    """Every second maker puts another name on KiCad's VCC, or has symbols of their own: "No symbol 'VIN' in library 'power'", for a rail
    that stood on the sheet."""
    from kicad_mcp.design.project import create_project
    from kicad_mcp.sch.hierarchy import add_sheet
    from kicad_mcp.sch.project_nets import project_nets
    root = create_project(str(work / "g"), "g")["schematic"]
    add_sheet(root, "psu")
    psu = str(Path(root).with_name("psu.kicad_sch"))
    for sheet, ref, x in ((root, "R1", 101.6), (root, "R2", 165.1), (psu, "R3", 101.6)):
        SC.add_symbol(sheet, "Device:R", x, 127, ref=ref, value="1k")
    SC.add_symbol(psu, "power:VCC", 50.8, 50.8, value="VIN_RAW")
    SC.connect_power(root, "R1.1", "+5V")
    N.reconnect_pin(root, "R1.1", "VIN_RAW")
    SC.connect_power(root, "R2.1", "VIN_RAW"), SC.connect_power(psu, "R3.1", "VIN_RAW")
    assert project_nets(root)["VIN_RAW"] == {"R1.1", "R2.1", "R3.1"}
    with pytest.raises(KeyError, match="VIN_ROW"):
        SC.connect_power(root, "R2.2", "VIN_ROW")


def test_one_name_is_one_net_on_a_sheet_whatever_says_it(work):
    """A local label and a supply symbol or a global label of one name are one net to KiCad. Read as two, the move of a module on
    somebody's robot joined five of its nets and was told as five pins that had had no connection."""
    import itertools

    from kicad_mcp.design.sync import get_netlist
    from kicad_mcp.sch.hierarchy import add_sheet
    from kicad_mcp.sch.nets_kept import joins
    for i, (a, b) in enumerate(itertools.combinations(("local", "global", "hierarchical", "power"), 2)):
        root = create_project(str(Path(work) / f"n{i}"), "t")["schematic"]
        sch = add_sheet(root, "Sub", x_mm=152.4, y_mm=50.8)["file"]
        for ref, x, kind in (("R1", 50.8, a), ("R2", 101.6, b)):
            SC.add_symbol(sch, "Device:R", x, 50.8, ref=ref)
            SC.connect_power(sch, ref + ".1", "+3V3") if kind == "power" else SC.label_pin(sch, ref + ".1", "+3V3", kind=kind)
        both = {"R1.1", "R2.1"}
        assert any(both <= set(n["pins"]) for n in get_netlist(root)["nets"]), (a, b)
        assert any(both <= pins for pins, _ in joins(SC.Sch(sch))), (a, b)
        m = _Model(SC.Sch(sch))
        assert m.comp(m.pins["R1.1"]["node"]) == m.comp(m.pins["R2.1"]["node"]), (a, b)


def test_no_connect_pins_on_one_point_are_apart(work):
    """An M.2 socket's 18 unused pins are drawn on one point: to KiCad each stays alone, whatever touches it. Read as one net, a
    part that a move put beside them was said to join them."""
    from kicad_mcp.design.sync import get_netlist
    from kicad_mcp.sch.nets_kept import joins
    sch = create_project(str(Path(work) / "nc"), "t")["schematic"]
    pin = '(pin {} line (at -5.08 {} 0) (length 2.54) (name "{}" (effects (font (size 1.27 1.27)))) (number "{}" (effects (font (size 1.27 1.27)))))'
    Path(sch).with_name("Mine.kicad_sym").write_text(
        '(kicad_symbol_lib (version 20241209) (generator "t")\n(symbol "Sock" (property "Reference" "J" (at 0 6 0) (effects (font (size 1.27 1.27)))) '
        '(property "Value" "Sock" (at 0 -6 0) (effects (font (size 1.27 1.27))))\n(symbol "Sock_1_1" (rectangle (start -2.54 2.54) (end 2.54 -2.54) '
        "(stroke (width 0) (type default)) (fill (type none)))\n" + "\n".join(
            pin.format(kind, y, name, n) for kind, y, name, n in (("no_connect", 1.27, "NC", 1), ("no_connect", 1.27, "NC", 2), ("passive", -1.27, "A", 3), ("passive", -1.27, "A", 4),
                                                              ("passive", 2.54, "P", 7), ("passive", -2.54, "P", 7), ("passive", 0, "B", 8)))
        + ")))", encoding="utf-8")
    Path(sch).with_name("sym-lib-table").write_text(
        '(sym_lib_table (version 7)\n  (lib (name "Mine")(type "KiCad")(uri "${KIPRJMOD}/Mine.kicad_sym")(options "")(descr ""))\n)', encoding="utf-8")
    SC.add_symbol(sch, "Mine:Sock", 76.2, 76.2, ref="J1")
    SC.add_label(sch, "N", 71.12, 74.93)
    SC.add_wire(sch, [[71.12, 73.66], [68.58, 73.66], [68.58, 76.2], [71.12, 76.2]])      # the first drawing of pad 7 to pin 8
    want = [["J1.1"], ["J1.2"], ["J1.3", "J1.4"], ["J1.7", "J1.8"]]
    open7 = [["J1.7"]]      # its other drawing has no wire: two nets to KiCad, one pad to the grid new wires are laid on
    assert sorted(sorted(n["pins"]) for n in get_netlist(sch)["nets"]) == sorted(want + open7)
    assert sorted(sorted(pins) for pins, _ in joins(SC.Sch(sch)) if pins) == sorted(want + open7)
    m, grid = _Model(SC.Sch(sch)), {}
    for q, p in m.pins.items():
        grid.setdefault(m.comp(p["node"]), []).append(q)
    assert sorted(map(sorted, grid.values())) == want


def test_hidden_supply_pins_are_one_net_to_new_wires_too(work):
    """Two old logic chips whose hidden VCC pins meet by name alone: a wire between them was drawn, though KiCad has them joined."""
    from kicad_mcp.design.sync import get_netlist
    sch = create_project(str(Path(work) / "hid"), "t")["schematic"]
    pin = '(pin {} line (at -5.08 {} 0) (length 2.54) {} (name "{}" (effects (font (size 1.27 1.27)))) (number "{}" (effects (font (size 1.27 1.27)))))'
    Path(sch).with_name("Mine.kicad_sym").write_text(
        '(kicad_symbol_lib (version 20241209) (generator "t")\n(symbol "Old" (property "Reference" "U" (at 0 6 0) (effects (font (size 1.27 1.27)))) '
        '(property "Value" "Old" (at 0 -6 0) (effects (font (size 1.27 1.27))))\n(symbol "Old_1_1" (rectangle (start -2.54 2.54) (end 2.54 -2.54) '
        "(stroke (width 0) (type default)) (fill (type none)))\n" + pin.format("power_in", 1.27, "(hide yes)", "VCC", 1)
        + pin.format("power_in", -1.27, "", "VCC", 2) + ")))", encoding="utf-8")
    Path(sch).with_name("sym-lib-table").write_text(
        '(sym_lib_table (version 7)\n  (lib (name "Mine")(type "KiCad")(uri "${KIPRJMOD}/Mine.kicad_sym")(options "")(descr ""))\n)', encoding="utf-8")
    SC.add_symbol(sch, "Mine:Old", 76.2, 76.2, ref="U1")
    SC.add_symbol(sch, "Mine:Old", 127, 76.2, ref="U2")
    m, grid = _Model(SC.Sch(sch)), {}
    for q, p in m.pins.items():
        grid.setdefault(m.comp(p["node"]), set()).add(q)
    kicad = {frozenset(n["pins"]) for n in get_netlist(sch)["nets"]}
    assert set(map(frozenset, grid.values())) == kicad and frozenset({"U1.1", "U2.1"}) in kicad

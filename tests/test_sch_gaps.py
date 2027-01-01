"""Nothing on a sheet is drawn on anything else, and parts, wires and texts keep the style's gaps: the drawing check fails
below them, the layout holds them, chips are drawn longer where they need the room, and a sheet drawn again keeps every
connection. The faults planted are those seen on the drone board's first sheets, where text was taken a fifth narrower than
KiCad draws it."""
from __future__ import annotations

import random
import re
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp.app import cli
from kicad_mcp.checks.cli_tools import run_erc
from kicad_mcp.design.netlist_design import design_from_netlist
from kicad_mcp.design.project import create_project
from kicad_mcp.design.redraw import read_sheet, redraw_schematic
from kicad_mcp.design.sync import get_netlist
from kicad_mcp.kicad import sexpr as S
from kicad_mcp.sch import schematic as SC
from kicad_mcp.sch import sch_autoplace as A
from kicad_mcp.sch import nets_kept as K
from kicad_mcp.sch import sch_compose as C
from kicad_mcp.sch import sch_router as R
from kicad_mcp.sch import symbol_stretch as L
from kicad_mcp.sch import text_size as T
from kicad_mcp.sch.sch_drawing_check import _sheet
from kicad_mcp.sch.netlist import parts_and_nets, pin_alternates
from kicad_mcp.sch.style import FIELDS


def _new(work, name="t"):
    return create_project(str(Path(work) / name), "t")["schematic"]


def _kinds(sch, **style):
    return {i["kind"] for i in _sheet(Path(sch), **style)}


def _wire(sch, *pts):
    SC.add_wire(sch, [list(p) for p in pts])


def test_text_is_as_wide_as_kicad_draws_it(work):
    """Catches: a flat share of the size per letter (0.72 to 0.8), a quarter short for capitals."""
    sch = _new(work)
    words = ["CURR_ADC", "ESC_VBAT", "mill", "+3V3", "OSC_IN", "USB_D-", "W25Q32JVSS", "Ijl.,!", "&@%=<>", "~{RESET}"]
    for i, text in enumerate(words):
        _wire(sch, (50.8, 25.4 + 7.62 * i), (60.96, 25.4 + 7.62 * i))
        SC.add_label(sch, text, 60.96, 25.4 + 7.62 * i)
    out = Path(work) / "svg"
    cli("sch", "export", "svg", "-o", str(out), sch)
    drawn = re.findall(r'<g class="stroked-text"><desc>([^<]*)</desc>(.*?)</g>', next(out.glob("*.svg")).read_text(encoding="utf-8"), re.S)
    seen = 0
    for text, path in drawn:
        text = text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
        if text in words:
            xs = [float(x) for x in re.findall(r"[ML](-?[\d.]+) ", path)]
            seen += 1
            assert -0.05 <= T.width(text) - (max(xs) - min(xs)) <= 0.7, (text, T.width(text), max(xs) - min(xs))
    assert seen == len(words), seen


def test_the_least_gaps_are_settings_of_the_project():
    assert {k: FIELDS[k][0] for k in ("min_clearance", "wire_gap", "text_gap")} == {"min_clearance": 2.54, "wire_gap": 2.54, "text_gap": 1.27}


def _two_resistors(work, x2=127.0, y2=101.6):
    sch = _new(work)
    for ref, x, y in (("R1", 101.6, 101.6), ("R2", x2, y2)):
        SC.add_symbol(sch, "Device:R", x, y, ref=ref, value="10k")
        SC.connect_power(sch, f"{ref}.1", "+3V3")
        SC.connect_power(sch, f"{ref}.2", "GND")
    return sch


def test_each_kind_of_fault_is_found(work):
    """One fault planted on a clean sheet at a time, and the clean sheet has none."""
    def clean(name):
        return _two_resistors(Path(work) / name)
    assert not _kinds(clean("ok"))

    sch = clean("near")                 # R2's symbol close to R1's name
    SC.add_symbol(sch, "Device:R", 107.95, 101.6, ref="R3", value="1")
    assert {"text_tight", "too_close"} & _kinds(sch)

    sch = clean("tight")                # a wire 0.6 mm under a name: clear of it, and too near
    box = next(b for n, _, b in T.fields(next(t for _, _, t in SC.Sch(sch).placed() if SC._prop(t, "Reference") == "R1")) if n == "Value")
    y = next(k * 1.27 for k in range(200) if k * 1.27 > box[3])
    _wire(sch, (box[0] - 10.16, y), (box[2] + 10.16, y))
    assert "text_tight" in _kinds(sch) and "text_tight" not in _kinds(sch, text_gap=0.0)

    sch = clean("beside")               # two nets close side by side
    _wire(sch, (50.8, 50.8), (76.2, 50.8))
    _wire(sch, (50.8, 52.07), (76.2, 52.07))
    assert "wires_side_by_side" in _kinds(sch) and "wires_side_by_side" not in _kinds(sch, wire_gap=1.27)

    sch = clean("adrift")               # a name left far from its part
    s = SC.Sch(sch)
    s.text = re.sub(r'(\(property "Reference" "R1"\s*\(at )[-\d.]+ [-\d.]+', r"\g<1>152.4 152.4", s.text, count=1)
    s.save()
    assert "text_adrift" in _kinds(sch)

    for name, way in (("detour", [(101.6, 48.26), (101.6, 152.4), (111.76, 152.4), (111.76, 48.26)]),
                      ("bends", [(101.6, 48.26), (104.14, 48.26), (104.14, 45.72), (106.68, 45.72), (106.68, 48.26), (111.76, 48.26)])):
        sch = _new(Path(work) / name)
        for ref, x in (("R1", 101.6), ("R2", 111.76)):
            SC.add_symbol(sch, "Device:R", x, 44.45, ref=ref, value="1")
        _wire(sch, *way)
        assert f"wire_{name}" in _kinds(sch), name

    sch = _new(Path(work) / "named")    # two pins side by side, joined by a name each
    for ref, x in (("R1", 101.6), ("R2", 111.76)):
        SC.add_symbol(sch, "Device:R", x, 44.45, ref=ref, value="1")
        SC.label_pin(sch, f"{ref}.2", "A")
    assert "near_but_named" in _kinds(sch)


def test_a_label_over_a_pins_number_and_a_wire_along_a_pin_are_found(work):
    sch = _new(work)
    SC.add_symbol(sch, "Connector_Generic:Conn_01x04", 101.6, 101.6, ref="J1")
    assert not {"text_overlap", "wire_through_part"} & _kinds(sch)
    p = next(q for q in SC.get_symbol_pins(sch, "J1") if q["pin"] == "J1.2")
    x, y, (ox, _) = p["x_mm"], p["y_mm"], p["outward"]
    before = Path(sch).read_bytes()
    SC.add_label(sch, "NAME", x, y, rotation_deg=0 if ox < 0 else 180)          # read back over its own pin, where the number is
    assert "text_overlap" in _kinds(sch)
    Path(sch).write_bytes(before)
    _wire(sch, (x - ox * 2.54, y - 5.08), (x - ox * 2.54, y + 5.08))      # across the pins' lines
    assert "wire_through_part" in _kinds(sch)


def test_one_letter_names_on_neighbouring_pins_are_no_fault(work):
    """Catches: a level label of one letter, taller than wide, taken for one that reads upwards."""
    sch = _new(work)
    SC.add_symbol(sch, "Connector_Generic:Conn_01x02", 60.96, 60.96, ref="J1")
    for pin, net in (("J1.1", "A"), ("J1.2", "C")):
        SC.label_pin(sch, pin, net)
    assert "text_tight" not in _kinds(sch)


def test_a_dot_joins_wires_that_cross(work):
    """Catches: two crossing wires with a joint on them counted as two nets by the check."""
    sch = _new(work)
    _wire(sch, (50.8, 50.8), (76.2, 50.8))
    _wire(sch, (63.5, 38.1), (63.5, 63.5))
    assert "wires_cross" in _kinds(sch)
    SC.add_junction(sch, 63.5, 50.8)
    assert "wires_cross" not in _kinds(sch)


CHIP = "MCU_ST_STM32F0:STM32F072C8Tx"


def test_a_longer_symbol_is_the_same_part(work):
    """Every pin keeps its number, name, type and order; only distances grow; what is past a cut moves by it."""
    sch = SC.Sch(_new(work))
    text = SC._resolve_symbol(CHIP, sch.path.parent)
    was = SC._lib_pins(S.parse(text), 1)
    cuts = (("y", 5.0, 5.08), ("x", 0.0, 2.54), ("y", -10.0, 2.54))
    new = S.parse(L.stretched(text, cuts, L.name_of(CHIP, "U1"), CHIP))
    now = SC._lib_pins(new, 1)
    keys = ("number", "name", "type", "length", "angle", "hidden")
    assert [tuple(p[k] for k in keys) for p in was] == [tuple(p[k] for k in keys) for p in now]
    for p, q in zip(was, now):
        assert q["y"] - p["y"] == pytest.approx(5.08 * (p["y"] > 5) + 2.54 * (p["y"] > -10)), p["number"]
        assert q["x"] - p["x"] == pytest.approx(2.54 * (p["x"] > 0)), p["number"]
    assert SC._prop(new, L.MADE_FROM) == CHIP and SC._prop(new, "Footprint") == SC._prop(S.parse(text), "Footprint")


def _chip_sheet(work):
    """A 48-pin controller with a capacitor on each supply pin and parts on neighbouring pins: more than its 2.54 mm pin
    spacing has room for."""
    sch = _new(work)
    SC.add_symbol(sch, CHIP, 127, 101.6, ref="U1", footprint="Package_QFP:LQFP-48_7x7mm_P0.5mm")
    pins = {p["pin"]: p for p in SC.get_symbol_pins(sch, "U1")}
    sup = [q for q, p in pins.items() if p["name"].startswith("VDD") or p["name"] == "VBAT"]
    gnd = [q for q, p in pins.items() if p["name"].startswith("VSS")]
    side = sorted((q for q, p in pins.items() if p["outward"] == [1, 0]), key=lambda q: pins[q]["y_mm"])[:4]
    power, nets = {"+3V3": list(sup), "GND": list(gnd)}, {}
    for i, q in enumerate(sup, 1):
        SC.add_symbol(sch, "Device:C", 30 + 10 * i, 30, ref=f"C{i}", value="100n 16V")
        power["+3V3"].append(f"C{i}.1")
        power["GND"].append(f"C{i}.2")
    for i, q in enumerate(side, 1):
        SC.add_symbol(sch, "Device:R", 30 + 10 * i, 170, ref=f"R{i}", value="10k")
        nets[f"SENSE_{i}"] = [q, f"R{i}.1"]
        power["GND"].append(f"R{i}.2")
    used = {q for v in [*nets.values(), *power.values()] for q in v}
    return sch, nets, power, [q for q in pins if q not in used]


def test_a_crowded_chip_is_drawn_longer_and_kicad_agrees(work):
    sch, nets, power, nc = _chip_sheet(work)
    out = A.auto_layout_schematic(sch, nets, power=power, no_connect=nc)
    assert out["stretched"] == ["U1"] and not _sheet(Path(sch))
    got = {frozenset(n["pins"]): n["name"] for n in get_netlist(sch)["nets"]}
    assert all(frozenset(v) in got for v in nets.values()) and all(got.get(frozenset(v)) == k for k, v in power.items())
    folder = Path(sch).parent
    assert (folder / "stretched.kicad_sym").exists() and '"stretched"' in (folder / "sym-lib-table").read_text(encoding="utf-8")
    kinds = {x["type"] for x in run_erc(sch, max_items=500)["details"]}
    assert not {"lib_symbol_issues", "lib_symbol_mismatch"} & kinds, kinds
    chip = next(c for c in get_netlist(sch)["components"] if c["ref"] == "U1")
    assert chip["footprint"] == "Package_QFP:LQFP-48_7x7mm_P0.5mm"
    # the other checks still know it for the chip it is
    parts, _ = parts_and_nets(sch)
    assert parts["U1"]["lib"] == CHIP and pin_alternates(sch, CHIP), parts["U1"]["lib"]


@pytest.mark.parametrize("crystal", ["Device:Crystal", "Device:Crystal_GND2", "Device:Crystal_GND24"])
def test_a_crystal_stands_at_its_chip_by_wire(work, crystal):
    """Catches: a crystal and its two capacitors drawn far off, joined to the chip by name only."""
    sch, nets, power, nc = _chip_sheet(work)
    SC.add_symbol(sch, crystal, 40, 200, ref="Y1", value="8MHz")
    two = sorted(p["pin"] for p in SC.get_symbol_pins(sch, "Y1") if p["name"] != "G" and p["type"] == "passive")
    ends = [q for q in two if q.split(".")[1] in ("1", "3" if "GND" in crystal else "2")]
    power["GND"] += [p["pin"] for p in SC.get_symbol_pins(sch, "Y1") if p["pin"] not in ends]
    osc = [p["pin"] for p in SC.get_symbol_pins(sch, "U1") if p["name"].startswith(("PF0", "PF1"))]
    assert len(osc) == 2 and len(ends) == 2, (osc, ends)
    for i, (a, b) in enumerate(zip(osc, ends), 1):
        SC.add_symbol(sch, "Device:C", 60 + 10 * i, 200, ref=f"C9{i}", value="12p")
        nets[f"OSC_{i}"] = [a, b, f"C9{i}.1"]
        power["GND"].append(f"C9{i}.2")
    A.auto_layout_schematic(sch, nets, power=power, no_connect=[q for q in nc if q not in osc])
    assert not _sheet(Path(sch)), _sheet(Path(sch))
    named = re.findall(r'\(label "(OSC_\d)"', Path(sch).read_text(encoding="utf-8"))
    assert len(named) == len(set(named)), named         # one name on each wire, none in place of it
    got = {n["name"].lstrip("/"): set(n["pins"]) for n in get_netlist(sch)["nets"]}
    assert all({*nets[f"OSC_{i}"]} in got.values() for i in (1, 2)), got
    at = {p["pin"]: (p["x_mm"], p["y_mm"]) for r in ("U1", "Y1") for p in SC.get_symbol_pins(sch, r)}
    assert all(abs(at[a][0] - at[b][0]) + abs(at[a][1] - at[b][1]) < 60 for a, b in zip(osc, ends))


def test_a_longer_plug_keeps_its_pins_boxes(work):
    """Catches: the cut that lets room in between two pins going through the little box drawn at one of them."""
    text = SC._resolve_symbol("Connector_Generic:Conn_01x04", Path(work))
    boxes = lambda b: sorted(round(abs(float(a) - float(c)), 3) for a, c in re.findall(  # noqa: E731
        r"\(start [-\d.]+ ([-\d.]+)\)\s*\(end [-\d.]+ ([-\d.]+)\)", b))
    ys = sorted({p["y"] for p in SC._lib_pins(S.parse(text), 1)})
    cuts = C.least_cuts([("y", a, b, 5.0) for a, b in zip(ys, ys[1:])], {"x": 1, "y": 1})
    longer = L.stretched(text, cuts, "stretched:J", "J")
    assert len(cuts) == 3 and boxes(longer)[:4] == boxes(text)[:4] == [0.254] * 4, boxes(longer)
    assert boxes(longer)[4] > boxes(text)[4]


def test_room_is_put_in_only_where_it_is_wanted():
    """One cut serves the pins on both sides, and a gap that is wide enough already gets none."""
    assert C.least_cuts([("y", 0.0, 2.54, 5.0), ("y", 0.0, 2.54, 3.0)], {"x": 1, "y": 1}) == (("y", 1.905, 5.08),)
    assert C.least_cuts([("y", 0.0, 2.54, 5.0)], {"x": 1, "y": 0}) == ()


NET = """
@supply
J1 Connector_Generic:Conn_01x02 IN Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical
U1 Regulator_Linear:AMS1117-3.3 AMS1117-3.3 SOT223
C1-C2 C 10u 0805
@logic
U2 Amplifier_Operational:LM358 LM358 SOIC8
R1-R4 R 10k 0603
C3 C 100n 0402
J2 Connector_Generic:Conn_01x04 IO Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical
+5V: J1.1 U1.VI C1.1
+3V3: U1.VO C2.1 R1.1 U2.V+ C3.1
GND: J1.2 U1.GND C1.2 C2.2 R2.2 U2.V- C3.2 J2.4
DIV: R1.2 R2.1 U2.3
FB: U2.2 R3.1 R4.1
OUT: U2.1 R4.2 J2.1
REF: R3.2 J2.2
NC: U2.5 U2.6 U2.7 J2.3
"""


def _pile_up(sch, seed=0):
    """Spoil the drawing and leave the connections: each part's name and value go somewhere near."""
    rng, s = random.Random(seed), SC.Sch(sch)
    end = next(S.top_level_blocks(s.text, "lib_symbols"))[1]        # the placed symbols, not the library's own
    s.text = s.text[:end] + re.sub(r'(\(property "(?:Reference|Value)" "[^#"][^"]*"\s*\(at )([-\d.]+) ([-\d.]+)',
                    lambda m: f"{m[1]}{float(m[2]) + rng.choice([-6.35, 6.35])} {float(m[3]) + rng.choice([-3.81, 3.81])}", s.text[end:])
    s.save()


def test_a_design_drawn_again_keeps_its_connections(work):
    out = Path(work) / "d"
    design_from_netlist(str(out), "d", NET, pcb=False)
    root = next(out.rglob("d.kicad_sch"))
    sheets = [root.parent / f"{n}.kicad_sch" for n in ("supply", "logic")]
    assert not [i for f in sheets for i in _sheet(f)]
    for i, f in enumerate(sheets):
        _pile_up(f, i)
    nets = {n["name"]: set(n["pins"]) for n in get_netlist(str(root))["nets"]}
    got = redraw_schematic(str(root))
    assert all(v["faults_before"] and not v["faults_after"] for v in got["sheets"].values()), got
    assert {n["name"]: set(n["pins"]) for n in get_netlist(str(root))["nets"]} == nets
    # the marks that tell ERC a rail is fed are still there
    assert not [x for x in run_erc(str(root), max_items=500)["details"] if x["severity"] == "error"]


def test_a_redraw_that_goes_wrong_puts_every_sheet_back(work, monkeypatch):
    out = Path(work) / "d"
    design_from_netlist(str(out), "d", NET, pcb=False)
    root = next(out.rglob("d.kicad_sch"))
    was = {f: f.read_bytes() for f in root.parent.glob("*.kicad_sch")}
    from kicad_mcp.design import redraw as RD
    real, calls = RD._joined, []
    monkeypatch.setattr(RD, "_joined", lambda r: calls.append(1) or ({} if len(calls) > 1 else real(r)))
    with pytest.raises(ValueError, match="differently"):
        redraw_schematic(str(root))
    assert {f: f.read_bytes() for f in root.parent.glob("*.kicad_sch")} == was


def test_a_sheet_with_a_rails_flag_on_its_own_is_drawn(work):
    """Mistake caught: a rail behind a fuse gets a flag, drawn as a block with no part on it. Put down first, it left the
    way the signals run with nothing to measure, and the whole design ended in "min() iterable argument is empty"."""
    plug = "Connector_Generic:Conn_01x02 X Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"
    sch = design_from_netlist(str(work / "fused"), "t", f"""J1 {plug}
J2 {plug}
RV1 Device:R_Potentiometer 10k Potentiometer_THT:Potentiometer_Bourns_3386P_Vertical
R1 R 10k 0603
F1 F 1A Fuse:Fuse_1812_4532Metric
VIN: J1.1 F1.1
+5V: F1.2 RV1.1 R1.1
GND: J1.2 RV1.3 J2.2
W: RV1.2 R1.2 J2.1
""", pcb=False)["sch"]
    assert not _kinds(sch)


def test_what_a_sheet_joins_is_what_kicad_joins(work):
    """Catches: two labels on one wire read as two nets, and drawn apart."""
    sch = _two_resistors(work)
    before = Path(sch).read_text(encoding="utf-8")
    assert read_sheet(sch)["power"].keys() == {"+3V3", "GND"} and Path(sch).read_text(encoding="utf-8") == before


def test_a_drawing_that_joins_two_nets_is_not_written(work, monkeypatch):
    """A wire between two nets, or one left out, planted in the finished drawing."""
    sch, nets, power, nc = _chip_sheet(work)
    before, real = Path(sch).read_bytes(), A._arrange
    for what in ("join", "part"):
        def spoil(*a, what=what, **k):
            d, *rest = real(*a, **k)
            if what == "join":
                p, q = d.pins[nets["SENSE_1"][0]], d.pins[nets["SENSE_3"][0]]
                d.segs += [(p, (p[0], q[1]), "x"), ((p[0], q[1]), q, "x")]
            else:
                p = d.pins[nets["SENSE_2"][1]]
                d.segs = [sg for sg in d.segs if p not in sg[:2]]
                d.labels = [lb for lb in d.labels if lb[6] != "SENSE_2"]
            return d, *rest
        monkeypatch.setattr(A, "_arrange", spoil)
        with pytest.raises(RuntimeError, match="nothing was written"):
            A.auto_layout_schematic(sch, nets, power=power, no_connect=nc)
        assert Path(sch).read_bytes() == before


def test_a_supply_symbol_of_the_projects_own_is_one(work):
    """Projects brought forward from KiCad 5 hold their supply symbols as <project>-rescue:GND, others draw their own: boardman told them by
    the library's name, so a redrawn sheet lost the nets' names, and the voltage check knew no supply."""
    from kicad_mcp.checks.check_voltages import _power_names, check_voltages
    sch = create_project(str(work / "own"), "own")["schematic"]
    for i, ref in enumerate(("R1", "R2", "R3")):
        SC.add_symbol(sch, "Device:R", 76.2 + 25.4 * i, 76.2, ref=ref, value="1k")
        SC.connect_power(sch, f"{ref}.1", "+3V3")
        SC.connect_power(sch, f"{ref}.2", "GND")
    text = Path(sch).read_text(encoding="utf-8")
    Path(sch).write_text(text.replace('"power:', '"own-rescue:'), encoding="utf-8")
    assert _power_names(sch) == {"+3V3", "GND"}
    assert set(read_sheet(sch)["power"]) == {"+3V3", "GND"}
    nets = lambda: {(n["name"], frozenset(n["pins"])) for n in get_netlist(sch)["nets"]}  # noqa: E731
    before = nets()
    redraw_schematic(sch)
    assert nets() == before
    assert check_voltages(sch)["nets"]["+3V3"] == 3.3


def test_names_as_other_people_write_them_survive_a_redraw(work):
    """Every SparkFun sheet was refused: a bar over a name (~{RESET}), a slash or a backslash in it, and a supply whose symbol
    is the project's own, or KiCad's VCC with another name on it."""
    sch = _new(work)
    for i in range(1, 7):
        SC.add_symbol(sch, "Device:R", 50.8 * i, 76.2, ref=f"R{i}", value="1k")
    names = {"~{RESET}": "global", "R{slash}~{W}": "local", "IO2\\CLK(RMII)": "global", "MOTOR A": "hierarchical"}
    for i, (name, kind) in enumerate(names.items(), 1):
        for pin in (f"R{i}.1", f"R{i + 1}.2"):
            SC.label_pin(sch, pin, name, kind=kind)
    for pin in ("R5.1", "R6.2"):
        SC.connect_power(sch, pin, "VCC")
    SC.connect_power(sch, "R6.1", "+3V3")
    SC.connect_power(sch, "R1.2", "+3V3")
    s = SC.Sch(sch)
    own = s.lib_symbol_text("power:+3V3").replace("power:+3V3", "Mine:3.3V").replace('"+3V3', '"3.3V')
    s.text = s.text.replace(s.lib_symbol_text("power:+3V3"), own).replace('"power:+3V3"', '"Mine:3.3V"').replace('"+3V3"', '"3.3V"')
    a, b = s.text.split("(sheet_instances") if "(sheet_instances" in s.text else (s.text, None)
    a = a.replace('(property "Value" "VCC"', '(property "Value" "VIN_5V"')
    s.text = a if b is None else a + "(sheet_instances" + b
    s.save()
    nets = {n["name"]: sorted(n["pins"]) for n in get_netlist(sch)["nets"]}
    assert {"~{RESET}", "/R{slash}~{W}", "IO2\\CLK(RMII)", "/MOTOR A", "3.3V", "VIN_5V"} <= set(nets), nets
    redraw_schematic(sch)
    assert {n["name"]: sorted(n["pins"]) for n in get_netlist(sch)["nets"]} == nets


def test_a_bus_is_no_net_name():
    from kicad_mcp.sch.sch_router import _NAME_OK
    assert all(map(_NAME_OK.fullmatch, ["~{RESET}", "FLASH_~{CS}", "I^{2}C", "A B", "R{slash}W", "D[0..7]", "IO1|IO2"]))
    assert not any(map(_NAME_OK.fullmatch, ["", " A", "A ", "A  B", "USB{D+ D-}", "{LED}", "MEM{A}", 'A"B', "~{", "A\nB"]))


def test_a_sheet_taken_over_from_another_project_is_read_by_its_own_names(work):
    """A sheet copied from an older design keeps that design's part names beside its own. Read alone it got the old ones, and a
    redraw that had drawn everything right was thrown away: "the drawing would part TP16.1 from R17.2"."""
    sch = _new(work)
    for i in (1, 2):
        SC.add_symbol(sch, "Device:R", 50.8 * i, 76.2, ref=f"R{i}", value="1k")
    SC.label_pin(sch, "R1.1", "BI"), SC.label_pin(sch, "R2.1", "BI")
    s = SC.Sch(sch)
    old = '(instances (project "older" (path "/aaaaaaaa-1111-4111-8111-111111111111" (reference "R6") (unit 1)))'
    s.text = s.text.replace("(instances", old, 1)
    s.save()
    redraw_schematic(sch)
    assert {"R1.1", "R2.1"} in [set(n["pins"]) for n in get_netlist(sch)["nets"]]


def _between_the_lines(work) -> str:
    """A sheet with a jack J1 whose pins all stand half a step off the grid and a part J2 with one such pin."""
    sch = _new(work)
    pin = '(pin passive line (at {} {} {}) (length 2.54) (name "{}" (effects (font (size 1.27 1.27)))) (number "{}" (effects (font (size 1.27 1.27)))))'
    parts = {"Jack": [(5.08, -1.905, 180), (5.08, 0.635, 180), (5.08, -0.635, 180), (5.08, 1.905, 180)],
             "Odd": [(5.08, 2.54, 180), (5.08, 0.635, 180), (5.08, -2.54, 180), (-5.08, 0, 0)]}
    Path(sch).with_name("Mine.kicad_sym").write_text('(kicad_symbol_lib (version 20241209) (generator "t")\n' + "\n".join(
        f'(symbol "{n}" (property "Reference" "J" (at 0 6 0) (effects (font (size 1.27 1.27)))) (property "Value" "{n}" (at 0 -6 0) '
        f'(effects (font (size 1.27 1.27))))\n(symbol "{n}_1_1" (rectangle (start -2.54 3.81) (end 2.54 -3.81) (stroke (width 0) '
        f'(type default)) (fill (type none)))\n' + "\n".join(pin.format(x, y, a, i, i) for i, (x, y, a) in enumerate(ps, 1)) + "))"
        for n, ps in parts.items()) + ")", encoding="utf-8")
    table = Path(sch).with_name("sym-lib-table")
    table.write_text('(sym_lib_table (version 7)\n  (lib (name "Mine")(type "KiCad")(uri "${KIPRJMOD}/Mine.kicad_sym")(options "")(descr ""))\n)', encoding="utf-8")
    for i, n in enumerate(("Jack", "Odd")):
        SC.add_symbol(sch, f"Mine:{n}", 76.2 + 76.2 * i, 76.2, ref=f"J{i + 1}")
    return sch


def test_pins_between_the_grid_lines_are_wired(work):
    """A jack drawn about its middle has every pin half a step off the grid, and another maker's part one pin alone: the wires
    ended beside them, and the whole redraw was refused."""
    sch = _between_the_lines(work)
    nets = {f"N{k}": [f"J1.{k}", f"J2.{k}"] for k in (1, 2, 3)}
    got = A.auto_layout_schematic(sch, nets, {"GND": ["J1.4", "J2.4"]})
    assert got["placed"] == 2
    read = {n["name"].lstrip("/"): sorted(n["pins"]) for n in get_netlist(sch)["nets"]}
    assert read["GND"] == ["J1.4", "J2.4"] and set(map(tuple, nets.values())) <= set(map(tuple, read.values())), read
    assert not _kinds(sch) - {"off_grid"}        # J2.2 itself


def test_a_wire_reaches_a_pin_that_stands_beside_the_grid(work):
    """connect_pins and connect_power ended on the nearest grid point, next to the pin, and answered that it was wired."""
    sch = _between_the_lines(work)
    groups = lambda: {frozenset(n["pins"]) for n in get_netlist(sch)["nets"] if len(n["pins"]) > 1}
    assert SC.connect_pins(sch, "J1.1", "J2.1")["wired"]
    assert SC.connect_pins(sch, "J1.2", "J2.2")["wired"]
    assert groups() == {frozenset({"J1.1", "J2.1"}), frozenset({"J1.2", "J2.2"})}
    SC.connect_power(sch, "J1.3", "+3V3")
    SC.connect_power(sch, "J2.3", "+3V3")
    SC.label_pin(sch, "J1.4", "N4")
    SC.label_pin(sch, "J2.4", "N4")
    assert groups() == {frozenset({f"J1.{k}", f"J2.{k}"}) for k in (1, 2, 3, 4)}


def test_a_new_wire_joins_one_that_runs_beside_the_grid(work):
    sch = _between_the_lines(work)
    a, b = (next(p for p in SC.get_symbol_pins(sch, r) if p["pin"] == r + ".2") for r in ("J1", "J2"))
    SC.add_wire(sch, [[a["x_mm"], a["y_mm"]], [b["x_mm"], a["y_mm"]], [b["x_mm"], b["y_mm"]]])
    SC.connect_pins(sch, "J2.4", "J1.2")
    assert {frozenset(n["pins"]) for n in get_netlist(sch)["nets"] if len(n["pins"]) > 1} == {frozenset({"J1.2", "J2.2", "J2.4"})}


def test_wires_that_would_join_something_else_beside_the_grid_are_not_written(work, monkeypatch):
    """What is drawn on a sheet beside the grid is read again before it is saved."""
    sch = _between_the_lines(work)
    monkeypatch.setattr(R._Model, "to_things", lambda self: [])
    before = Path(sch).read_text(encoding="utf-8")
    for do in (lambda: SC.connect_pins(sch, "J1.1", "J2.1"), lambda: SC.connect_power(sch, "J1.3", "+3V3")):
        with pytest.raises(ValueError, match="nothing was written"):
            do()
        assert Path(sch).read_text(encoding="utf-8") == before


def test_a_pin_number_or_name_with_a_dot_is_found(work):
    """RM3.1.1 was "No symbol 'RM3.1'": Olimex's resistor networks number their pins 1.1 to 4.2, and a module has pins called 3.3V."""
    from kicad_mcp.kicad.sexpr import ref_pin
    from kicad_mcp.sch.sch_nets import name_net, reconnect_pin
    assert [ref_pin(q) for q in ("U1.7", "RM3.1.1", "J2.3.3V", "1.1V_1.2", "#PWR05.1", "U3B.A1")] == [
        ("U1", "7"), ("RM3", "1.1"), ("J2", "3.3V"), ("1.1V_1", "2"), ("#PWR05", "1"), ("U3B", "A1")]
    sch = _new(work)
    pin = '(pin passive line (at {} {} {}) (length 2.54) (name "{}" (effects (font (size 1.27 1.27)))) (number "{}" (effects (font (size 1.27 1.27)))))'
    pins = [(-5.08, 1.27, 0, "A", "1.1"), (-5.08, -1.27, 0, "3.3V", "2.1"), (5.08, 1.27, 180, "B", "1.2"), (5.08, -1.27, 180, "C", "2.2")]
    Path(sch).with_name("Mine.kicad_sym").write_text(
        '(kicad_symbol_lib (version 20241209) (generator "t")\n(symbol "Pack" (property "Reference" "RM" (at 0 6 0) (effects (font (size 1.27 1.27)))) '
        '(property "Value" "Pack" (at 0 -6 0) (effects (font (size 1.27 1.27))))\n(symbol "Pack_1_1" (rectangle (start -2.54 2.54) (end 2.54 -2.54) '
        "(stroke (width 0) (type default)) (fill (type none)))\n" + "\n".join(pin.format(*p) for p in pins) + ")))", encoding="utf-8")
    Path(sch).with_name("sym-lib-table").write_text(
        '(sym_lib_table (version 7)\n  (lib (name "Mine")(type "KiCad")(uri "${KIPRJMOD}/Mine.kicad_sym")(options "")(descr ""))\n)', encoding="utf-8")
    SC.add_symbol(sch, "Mine:Pack", 76.2, 76.2, ref="RM3")
    SC.add_symbol(sch, "Mine:Pack", 127, 76.2, ref="RM4")
    SC.label_pin(sch, "RM3.1.1", "SDA")
    SC.label_pin(sch, "RM4.1.2", "SDA")
    name_net(sch, "RM3.2.2", "SCL")
    reconnect_pin(sch, "RM4.3.3V", "SCL")       # by its name
    nets = lambda: {n["name"].lstrip("/"): sorted(n["pins"]) for n in get_netlist(sch)["nets"] if len(n["pins"]) > 1}  # noqa: E731
    assert nets() == {"SDA": ["RM3.1.1", "RM4.1.2"], "SCL": ["RM3.2.2", "RM4.2.1"]}
    redraw_schematic(sch)
    assert nets() == {"SDA": ["RM3.1.1", "RM4.1.2"], "SCL": ["RM3.2.2", "RM4.2.1"]}


def test_a_sheets_ways_out_survive_a_redraw(work):
    """A net can leave a sheet under two labels, or under another name than the sheet above gives it, and a supply can too: the
    connection to the other sheet was left out, and the redraw refused."""
    from kicad_mcp.sch.hierarchy import add_sheet, add_sheet_pin
    root = _new(work)
    for name in ("psu", "load"):
        add_sheet(root, name, x_mm=50.8 if name == "psu" else 127)
        sub = str(Path(root).with_name(f"{name}.kicad_sch"))
        for i in (1, 2, 3):
            SC.add_symbol(sub, "Device:R", 50.8 * i, 76.2, ref=f"R{i + 3 * (name == 'load')}", value="1k")
    psu, load = (str(Path(root).with_name(f"{n}.kicad_sch")) for n in ("psu", "load"))
    for pin in ("R1.1", "R2.1"):
        SC.label_pin(psu, pin, "VDD")
    SC.label_pin(psu, "R1.1", "VOUT", kind="hierarchical"), SC.label_pin(psu, "R2.1", "MAIN", kind="hierarchical")
    SC.connect_power(psu, "R3.1", "+5V"), SC.label_pin(psu, "R3.1", "FIVE", kind="global")
    SC.label_pin(load, "R4.1", "VIN", kind="hierarchical"), SC.label_pin(load, "R5.1", "VIN", kind="hierarchical")
    SC.label_pin(load, "R6.1", "FIVE", kind="global")
    for box, pin in (("psu", "VOUT"), ("psu", "MAIN"), ("load", "VIN")):
        add_sheet_pin(root, box, pin)
        SC.label_pin(root, f"{box}.{pin}", "CORE" if pin != "MAIN" else "SPARE")
    joined = lambda: {frozenset(n["pins"]) for n in get_netlist(root)["nets"] if len(n["pins"]) > 1}  # noqa: E731
    was = joined()
    assert {"R1.1", "R2.1", "R4.1", "R5.1"} in was and {"R3.1", "R6.1"} in was, was
    got = redraw_schematic(root)
    assert set(got["sheets"]) == {"psu", "load"} and joined() == was, got


def test_a_point_given_on_something_beside_the_grid_stays_on_it(work):
    """add_wire, add_label and add_junction moved every point to the grid, away from the very pin or wire whose place had been given."""
    sch = _between_the_lines(work)
    at = {p["pin"]: (p["x_mm"], p["y_mm"]) for r in ("J1", "J2") for p in SC.get_symbol_pins(sch, r)}
    a, b = at["J1.2"], at["J2.2"]
    SC.add_wire(sch, [a, (b[0], a[1]), b])
    mid = (round((a[0] + b[0]) / 2, 1), a[1])
    SC.add_wire(sch, [mid, (mid[0], 63.5)])
    SC.add_junction(sch, *mid)
    SC.add_label(sch, "A_NAME", *mid)
    SC.add_label(sch, "A_NAME", *at["J1.4"])
    SC.add_wire(sch, [(63.6, 63.4), (mid[0], 63.5)])
    (net,) = [n for n in get_netlist(sch)["nets"] if len(n["pins"]) > 1]
    assert net["name"].endswith("A_NAME") and sorted(net["pins"]) == ["J1.2", "J1.4", "J2.2"]
    ends = [[tuple(map(float, q[1:3])) for q in S.find(S.first(w, "pts"), "xy")] for w in S.find(SC.Sch(sch).tree, "wire")]
    assert all(p[0] == q[0] or p[1] == q[1] for p, q in ends) and ends[-1][0] == (63.5, 63.5)


def test_a_stub_out_of_a_pin_beside_the_grid_is_straight(work):
    sch = _between_the_lines(work)
    for k in (1, 2, 3, 4):
        SC.label_pin(sch, f"J1.{k}", f"N{k}")
    for w in S.find(SC.Sch(sch).tree, "wire"):
        (_, x0, y0), (_, x1, y1) = S.find(S.first(w, "pts"), "xy")
        assert y0 == y1 and x0 != x1


def test_what_new_wires_did_is_told_with_a_pin_drawn_twice():
    """Two drawings of one pad on two nets: compared one drawing at a time, a wire elsewhere was said to part the nets, and refused."""
    before = {(frozenset({"U1.9"}), frozenset()), (frozenset({"U1.9", "C1.1"}), frozenset({("G", "VCC")})), (frozenset({"R1.1"}), frozenset()),
              (frozenset({"R2.1"}), frozenset())}
    joined = {x for x in before if not x[0] & {"R1.1", "R2.1"}} | {(frozenset({"R1.1", "R2.1"}), frozenset())}
    assert K.other_than(before, joined, [{"R1.1", "R2.1"}]) == ""
    assert K.other_than(before, before, [{"R1.1", "R2.1"}]) == "leave R1.1 and R2.1 apart"
    assert K.other_than(before, joined, []) == "join R1.1 to R2.1"
    assert K.other_than(before, before, [{"R1.1", ("G", "VCC")}, {"Sub.OUT", "R2.1"}]) == "leave VCC and R1.1 apart"


def test_a_chain_of_sheets_with_the_same_labels_is_redrawn(work):
    """The data of one converter goes into the next: KiCad calls the second one's SDI net "/one/SDO", and the redraw took it for the
    second one's own SDO."""
    from kicad_mcp.sch.hierarchy import add_sheet, add_sheet_pin
    root = _new(work)
    for i, name in enumerate(("one", "two")):
        add_sheet(root, name, x_mm=50.8 + 76.2 * i)
        sub = str(Path(root).with_name(f"{name}.kicad_sch"))
        for k, label in enumerate(("SDI", "SDO")):
            ref = f"R{1 + k + 2 * i}"
            SC.add_symbol(sub, "Device:R", 50.8 + 50.8 * k, 76.2, ref=ref, value="1k")
            SC.label_pin(sub, f"{ref}.1", label, kind="hierarchical")
            add_sheet_pin(root, name, label)
    SC.connect_pins(root, "one.SDO", "two.SDI")
    nets = {n["name"]: sorted(n["pins"]) for n in get_netlist(root)["nets"]}
    assert nets["/one/SDO"] == ["R2.1", "R3.1"] and nets["/two/SDO"] == ["R4.1"], nets
    assert read_sheet(str(Path(root).with_name("two.kicad_sch")))["nets"] == {"SDI": ["R3.1"], "SDO": ["R4.1"]}
    redraw_schematic(root)
    assert {n["name"]: sorted(n["pins"]) for n in get_netlist(root)["nets"]} == nets

"""What a sheet's points and open pins are told to be connected to is what KiCad's own netlist and ERC say, for each way
KiCad joins things that is easy to get wrong.

Why: a pin missing from the answer, or a rail told to be ground, is read as a fact about the board.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from kicad_mcp.checks import check_voltages as CV
from kicad_mcp.sch import sch_graphics_variants as G
from kicad_mcp.sch import sch_project_more as M
from kicad_mcp.sch import sch_units_buses as U
from kicad_mcp.sch import schematic as SC
from kicad_mcp.sch.nets_kept import joins
from kicad_mcp.sch.sch_move import move_schematic_symbol
from kicad_mcp.sch.sch_router import route_schematic_nets
from kicad_mcp.kicad import sexpr as S
from kicad_mcp.app import KICAD_CLI


def _netlist(sch: str) -> dict:
    """{pin: the pins on its net} as kicad-cli reads the sheet."""
    out = Path(sch).with_suffix(".check.net")
    r = subprocess.run([str(KICAD_CLI), "sch", "export", "netlist", "-o", str(out), sch], capture_output=True, text=True,
                       timeout=120, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stdout + r.stderr
    nets = [{f"{S.first(d, 'ref')[1]}.{S.first(d, 'pin')[1]}" for d in S.find(n, "node")}
            for n in S.walk(S.first(S.parse(out.read_text(encoding="utf-8")), "nets"), "net")]
    return {p: n for n in nets for p in n}


def _open_pins(sch: str) -> set:
    from kicad_mcp.checks.cli_tools import run_erc
    rep = json.loads(Path(run_erc(sch, max_items=0)["report"]).read_text(encoding="utf-8"))
    return {f"{m[1]}.{m[2]}" for s in rep["sheets"] for v in s["violations"] if v["type"] == "pin_not_connected"
            if (m := re.match(r"Symbol (\S+) (?:Hidden pin|Pin) (\S+)", v["items"][0]["description"]))}


def _as_kicad(sch: str, pins: list[dict]):
    """Every pin's net, asked for at the pin's end, has the pins KiCad puts on it; the open pins are ERC's. And so has the reading of the
    whole sheet by which a move, a redraw and a rename tell whether they changed a net."""
    want = _netlist(sch)
    assert {p["pin"] for p in pins} <= set(want), (pins, want)
    for p in pins:
        got = M.schematic_connections_at(sch, p["x_mm"], p["y_mm"])
        assert set(got["pins"]) == want[p["pin"]] == set(got["net_pins"]), (p["pin"], got, want[p["pin"]])
    assert {p["pin"] for p in M.list_unconnected_pins(sch)["pins"]} == _open_pins(sch)
    read = {pin: pins for pins, _ in joins(SC.Sch(sch)) for pin in pins}
    assert {pin: read.get(pin) for pin in want} == want


def _edit(sch: str, change):
    p = Path(sch)
    old = p.read_text(encoding="utf-8")
    new = change(old)
    assert new != old
    p.write_text(new, encoding="utf-8")


def _own_drawing(sch: str, ref: str, name: str, change=lambda t: t):
    """Give one placed part a drawing of its own in the sheet, as KiCad saves one that is not the library's: a changed
    copy named `name` among the sheet's drawings, and lib_name on the part."""
    s = SC.Sch(sch)
    _, _, t = s.find_symbol(ref)
    lib_id = S.first(t, "lib_id")[1]
    a, b = G._embedded_span(s.text, lib_id)
    short = lib_id.split(":")[1]
    copy = s.text[a:b].replace(f'(symbol "{short}_', f'(symbol "{name}_').replace(f'(symbol "{lib_id}"', f'(symbol "{name}"', 1)
    text = s.text[:b] + "\n\t\t" + change(copy) + s.text[b:]
    s.text = text
    x, y, _ = s.find_symbol(ref)
    block = text[x:y].replace("(lib_id ", f'(lib_name "{name}")\n\t\t(lib_id ', 1)
    Path(sch).write_text(text[:x] + block + text[y:], encoding="utf-8")


def _wired(sch: str, lib_a="Device:R", lib_b="Device:R") -> list[dict]:
    """Two parts, the first one's pin 2 wired to the second one's pin 1; the other ends open."""
    a, b = SC.add_symbol(sch, lib_a, 50.8, 50.8), SC.add_symbol(sch, lib_b, 76.2, 50.8)
    SC.connect_pins(sch, a["pins"][1]["pin"], b["pins"][0]["pin"])
    return a["pins"] + b["pins"]


def test_a_part_with_its_own_drawing_in_the_sheet_is_read(project):
    """KiCad saves a drawing that differs from the library's under a name of its own and gives the part a lib_name.
    Catches: the drawing looked up by lib_id alone, so the part's pins are missing, or another drawing's are given."""
    sch = project["schematic"]
    pins = _wired(sch)
    _own_drawing(sch, "R2", "R_1", lambda t: t.replace('(name ""', '(name "own"'))
    _as_kicad(sch, pins)
    SC.set_symbol_field(sch, "R2", "Value", "10k")
    assert {p["name"] for p in SC.get_symbol_pins(sch, "R2")} == {"own"}
    units = U.list_symbol_units(schematic_path=sch, ref="R2")["units"]
    assert {p["name"] for p in units[0]["pins"]} == {"own"}, units

    r = G.set_symbol_pin_type(sch, "R2", "1", "input")
    assert r["symbols_affected"] == ["R2"], r
    assert [SC.get_symbol_pins(sch, ref)[0]["type"] for ref in ("R1", "R2")] == ["passive", "input"]


def test_the_only_drawing_in_the_sheet_may_be_the_parts_own(project):
    """The same with the library's drawing gone from the sheet, as KiCad leaves it when no part uses it."""
    sch = project["schematic"]
    pins = _wired(sch, "Device:R", "Device:C")
    _own_drawing(sch, "C1", "C_1")
    s = SC.Sch(sch)
    a, b = G._embedded_span(s.text, "Device:C")
    Path(sch).write_text(s.text[:a] + s.text[b:], encoding="utf-8")
    _as_kicad(sch, pins)
    assert {r for r, _, _ in M._symbol_boxes(SC.Sch(sch))} == {"R1", "C1"}


def test_pins_joined_inside_a_part_are_known_for_its_own_drawing_too(project):
    sch = project["schematic"]
    SC.add_symbol(sch, "Device:R", 50.8, 50.8)
    _own_drawing(sch, "R1", "R_1", lambda t: t.replace("(in_bom yes)", '(in_bom yes)\n\t\t\t(jumper_pin_groups ("1" "2"))', 1))
    assert CV._joined_inside(sch)["Device:R"] == [{"1", "2"}]


def test_a_part_whose_drawing_is_missing_is_named(project):
    """Catches: the part passed over in silence, so its open pins and its body are missing from a list that looks whole."""
    sch = project["schematic"]
    pins = _wired(sch, "Device:R", "Device:C")
    tools = {"open pins": lambda: M.list_unconnected_pins(sch), "region": lambda: M.schematic_items_in_region(sch, 0, 0, 200, 200),
             "at a point": lambda: M.schematic_connections_at(sch, pins[1]["x_mm"], pins[1]["y_mm"]),
             "at nothing": lambda: M.schematic_connections_at(sch, 5.08, 5.08), "layout": lambda: M.check_schematic_layout(sch),
             "the part": lambda: M.get_schematic_symbol(sch, "C1"), "fields": lambda: M.autoplace_fields(sch),
             "move": lambda: move_schematic_symbol(sch, "R1", 0, 2.54, relative=True), "wire": lambda: SC.connect_pins(sch, "R1.1", "R1.2"),
             "wires": lambda: route_schematic_nets(sch, {"N": ["R1.1", "R1.2"]}), "replace": lambda: M.replace_symbol(sch, "C1", "Device:C_Small")}
    whole = Path(sch).read_text(encoding="utf-8")
    assert not [n for n, f in tools.items() if "not_looked_at" in f()]
    Path(sch).write_text(whole, encoding="utf-8")
    s = SC.Sch(sch)
    a, b = G._embedded_span(s.text, "Device:C")
    Path(sch).write_text(s.text[:a] + s.text[b:], encoding="utf-8")
    for n, f in tools.items():
        said = f().get("not_looked_at", [])
        assert len(said) == 1 and said[0].startswith("C1:"), (n, said)
    assert "not_looked_at" not in M.get_schematic_symbol(sch, "R1")


def test_two_rails_with_a_flag_each_are_two_nets(project):
    """Catches: PWR_FLAG taken for a net name, which joins every flagged rail and ground into one."""
    sch, pins = project["schematic"], []
    for y, rail in ((50.8, "power:+5V"), (101.6, "power:GND")):
        r = SC.add_symbol(sch, "Device:R", 50.8, y)
        pins += r["pins"]
        at = r["pins"][0]
        SC.add_symbol(sch, rail, at["x_mm"], at["y_mm"])
        SC.add_symbol(sch, "power:PWR_FLAG", at["x_mm"], at["y_mm"])
    _as_kicad(sch, pins)


def test_names_join_whatever_kind_they_are(project):
    """A local label, a global label and a power symbol of one name are one net on a sheet."""
    sch, pins = project["schematic"], []
    for i, kind in enumerate(("local", "global", "hierarchical", "power")):
        r = SC.add_symbol(sch, "Device:R", 50.8 + 25.4 * i, 50.8)
        pins += r["pins"]
        if kind == "power":
            SC.add_symbol(sch, "power:+5V", r["pins"][0]["x_mm"], r["pins"][0]["y_mm"])
        else:
            SC.label_pin(sch, r["pins"][0]["pin"], "+5V", kind=kind)
    _as_kicad(sch, pins)


def test_a_hidden_supply_pin_is_on_the_net_of_its_name(project):
    """Old logic symbols hide their supply pins, and KiCad joins those by name with no wire."""
    sch, pins = project["schematic"], []
    for i in range(2):
        pins += SC.add_symbol(sch, "Regulator_Linear:AMS1117-3.3", 50.8 + 50.8 * i, 50.8)["pins"]
    r = SC.add_symbol(sch, "Device:R", 50.8, 101.6)
    SC.add_symbol(sch, "power:GND", r["pins"][1]["x_mm"], r["pins"][1]["y_mm"])
    _edit(sch, lambda t: re.sub(r'(\(pin power_in line)((?:(?!\(pin )[\s\S])*?\(name "GND")', r"\1 (hide yes)\2", t, count=1))
    _as_kicad(sch, pins + r["pins"])


def test_two_bus_entries_at_one_point_of_the_bus_are_two_nets(project):
    """Catches: the entries' ends on the bus taken for wire ends that meet, which joins the two members."""
    sch, pins = project["schematic"], []
    U.add_bus(sch, [[101.6, 50.8], [101.6, 101.6]])
    U.add_bus_label(sch, "D[0..1]", 101.6, 50.8)
    for i, dy in enumerate((2.54, -2.54)):
        e = U.add_bus_entry(sch, 101.6, 76.2, 2.54, dy)
        r = SC.add_symbol(sch, "Device:R", 127, 76.2 + dy * 10, rotation_deg=90)
        pins += r["pins"]
        end = min(r["pins"], key=lambda p: p["x_mm"])
        SC.add_wire(sch, [[104.14, 76.2 + dy], [104.14, end["y_mm"]], [end["x_mm"], end["y_mm"]]])
        SC.add_label(sch, f"D{i}", 104.14, end["y_mm"])
    _as_kicad(sch, pins)


def test_parts_are_named_as_in_this_project_not_the_one_they_came_from(project):
    """A sheet copied from another project keeps that one's references in the fields; KiCad goes by the instances.
    Catches: two parts called R1, and the net of one told for the other."""
    sch = project["schematic"]
    pins = _wired(sch)
    s = SC.Sch(sch)
    a, b, _ = s.find_symbol("R2")
    block = s.text[a:b].replace('(property "Reference" "R2"', '(property "Reference" "R1"')
    block = block.replace("(instances", """(instances
			(project "elsewhere"
				(path "/00000000-0000-4000-8000-000000000001"
					(reference "R1")
					(unit 1)
				)
			)""")
    Path(sch).write_text(s.text[:a] + block + s.text[b:], encoding="utf-8")
    _as_kicad(sch, pins)


def test_pins_stand_where_kicad_has_them_however_a_part_is_turned(project):
    """A transistor turned and mirrored in all twelve ways KiCad knows, with a name on each pin at the place boardman gives: the
    place is off by the part's size when one way is read as another, and its other pins may lie there."""
    from kicad_mcp.design.sync import get_netlist
    from kicad_mcp.sch.sch_project_more import get_symbol_info
    sch = project["schematic"]
    want = {}
    for i, (turn, mirror) in enumerate((t, m) for t in (0, 90, 180, 270) for m in (None, "x", "y")):
        ref = SC.add_symbol(sch, "Transistor_BJT:MMBT3904", 50.8 + 38.1 * (i % 4), 50.8 + 38.1 * (i // 4), rotation_deg=turn, mirror=mirror)["ref"]
        assert SC._sym_summary(SC.Sch(sch).find_units(ref)[0][2])["mirror"] == mirror
        for p in SC.get_symbol_pins(sch, ref):
            name = f"{ref}_{p['name']}"
            SC.add_label(sch, name, p["x_mm"], p["y_mm"])
            want["/" + name] = [p["pin"]]
    nets = {n["name"]: n["pins"] for n in get_netlist(sch)["nets"]}
    assert len(want) == 36 and {k: nets.get(k) for k in want} == want
    pins = [(p["number"], p["unit"]) for p in get_symbol_info("74xx:74LS00")["pins"]]
    assert len(pins) == len(set(pins)) == 14        # its De Morgan drawing has them again


def test_a_sheet_the_project_does_not_use_takes_no_net_of_another_part(project):
    """A sheet left in the folder whose R1 is not the design's R1 (usb.kicad_sch of KiCad's Jetson demo). Catches: the design's net given for it, with the pins that are
    on that one."""
    import shutil
    from kicad_mcp.sch.hierarchy import add_sheet
    sch = project["schematic"]
    left = Path(sch).with_name("left.kicad_sch")
    shutil.copy2(sch, left)
    for path, net in ((sch, "HERE"), (str(left), "THERE")):
        SC.add_symbol(path, "Device:R", 50.8, 50.8, ref="R1" if path == sch else "R2")
        SC.label_pin(path, "R1.1" if path == sch else "R2.1", net)
    left.write_text(left.read_text(encoding="utf-8").replace('"R2"', '"R1"'), encoding="utf-8")
    at = lambda path: M.schematic_connections_at(path, *(next(p for p in SC.get_symbol_pins(path, "R1") if p["pin"] == "R1.1")[k] for k in ("x_mm", "y_mm")))  # noqa: E731
    assert at(sch)["net"] == "/HERE" and "note" not in at(sch)
    got = at(str(left))
    assert got["net"] is None and got["labels"] == ["THERE"] and got["net_pins"] == ["R1.1"] and "left.kicad_sch" in got["note"], got
    add_sheet(sch, "used", file="left.kicad_sch")
    assert "note" not in at(str(left))

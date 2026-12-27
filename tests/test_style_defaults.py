"""With no style set, a GND rail is drawn as signal ground (power:GND), whether a power op adds a symbol
or joins a rail nearby; and the style tools take schematic_path like every other schematic tool.

Practice run01 F12(3)/(4): the default drew power:Earth (protective earth) for every signal GND, an
sch_apply batch answered power:Earth for drawn symbols and power:GND for joined pins, and
get.schematic_style refused schematic_path.
"""
from __future__ import annotations

import re
from pathlib import Path


def test_default_ground_is_signal_gnd_in_a_batch(project):
    """Fails if the default ground symbol is anything but power:GND, on the sheet or in the answer."""
    from kicad_mcp.design.batch import sch_apply
    sch = project["schematic"]
    ops = [{"op": "place", "lib_id": "Device:R", "at": [101.6 + 7.62 * i, 101.6], "value": "10k", "ref": f"R{i + 1}",
            "rotation_deg": 90} for i in range(3)]
    ops += [{"op": "power", "pin": f"R{i + 1}.1", "power": "GND"} for i in range(3)]
    out = sch_apply(sch, ops, verify=False)
    drawn = set(re.findall(r'\(lib_id "(power:[^"]+)"\)', Path(sch).read_text(encoding="utf-8")))
    assert drawn == {"power:GND"}, drawn
    said = {r["power"] for r in out["results"] if "power" in r}
    assert said == {"power:GND"}, said


def test_style_tools_take_schematic_path(project):
    """Fails if get/set schematic_style refuse schematic_path (every other schematic tool's name)."""
    from kicad_mcp.app import call_family
    sch = project["schematic"]
    call_family("set", schematic_style={"schematic_path": sch, "settings": {"ground_symbol": "gndref"}})
    a = call_family("get", schematic_style={"schematic_path": sch})
    b = call_family("get", schematic_style={"path": str(Path(sch).parent)})
    assert a == b and a["settings"]["ground_symbol"] == "gndref", a["settings"]
    try:
        call_family("get", schematic_style={})
    except ValueError as e:
        assert "schematic_path" in str(e)
    else:
        raise AssertionError("no path accepted")

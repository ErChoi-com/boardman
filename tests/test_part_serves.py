"""Which chip a small part belongs to: what the netlist says (NEAR=), then the sheet it is drawn on.

Why: a flight controller's rails feed twenty chips each, and boardman dealt their capacitors out by count. The 3.3 V
regulator's output capacitor was held to the microcontroller, the flash chip's to a buck's coil, and the limits that
followed from it could not be met. These tests fail if a capacitor is held to a chip of another sheet, if a word of the
user's is not carried from the netlist to the symbol, the footprint and the placement, or if a wrong one is swallowed.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from kicad_mcp.design import netlist_design as ND
from kicad_mcp.pcb import placer as PL
from kicad_mcp.app import load
from kicad_mcp.sch.hierarchy import symbol_places
from kicad_mcp.pcb.layout import snapshot

CHIP = "Regulator_Linear:TLV75533PDRV"
TWO = f"""@one
U1 {CHIP} TLV75533
C1 C 10u 0603
C2 C 1u 0402
@two
U2 {CHIP} TLV75533
C3 C 10u 0603
C4 C 1u 0402 NEAR=U1.IN
C5 C 1u 0402
+5V: U1.IN U1.EN U2.IN U2.EN C2.1 C4.1 C5.1
+3V3: U1.OUT C1.1
+3V3B: U2.OUT C3.1
GND: U1.GND U2.GND C1.2 C2.2 C3.2 C4.2 C5.2
NC: U1.NC U2.NC
"""


def _part(ref, pads, *, value="", sheet="/a", at=(0, 0), near=None, size=1.0):
    """A part as snapshot() gives it: pads {number: net}, or {number: (net, function)}."""
    pads = [{"num": n, "net": v[0] if isinstance(v, tuple) else v, "fn": v[1] if isinstance(v, tuple) else "", "lx": float(i), "ly": 0.0,
             "type": "smd"} for i, (n, v) in enumerate(pads.items())]
    return PL.Part({"ref": ref, "value": value, "footprint": "x", "x": 0, "y": 0, "lbbox": [-size, -size, size, size], "pad_list": pads,
                    "sch": [sheet, *at], "near": near})


def _anchors(parts):
    PL.classify(parts, [], PL.validate_rules(None))
    return {p.ref: (p.role, p.anchor[0].ref if p.anchor else None) for p in parts}


def _chip(ref, sheet, n=8):
    return _part(ref, {"1": "+3V3", "2": "GND", **{str(k): f"{ref}_{k}" for k in range(3, n)}}, sheet=sheet)


def test_a_cap_serves_the_chip_drawn_on_its_sheet():
    """Three caps on the sheet of a small chip: all serve it, though the big one elsewhere has none."""
    caps = [_part(f"C{i}", {"1": "+3V3", "2": "GND"}, value="100n", sheet="/b") for i in (1, 2, 3)]
    got = _anchors([_chip("U1", "/a", 40), _chip("U2", "/b"), *caps])
    assert [got[c.ref] for c in caps] == [("decap", "U2")] * 3


def test_a_cap_drawn_beside_a_connector_is_for_what_is_plugged_in():
    """On a sheet with a connector and none of the rail's chips; with a chip there it is that chip's."""
    for more, want in (([], ("attached", "J1")), ([_chip("U2", "/ports")], ("decap", "U2"))):
        j = _part("J1", {"1": "+3V3", "2": "GND", "3": "SIG"}, sheet="/ports")
        c = _part("C1", {"1": "+3V3", "2": "GND"}, value="10u", sheet="/ports")
        assert _anchors([_chip("U1", "/a", 40), *more, j, c])["C1"] == want


def test_the_users_word_beats_the_sheet_and_a_wrong_one_is_ignored():
    for near, chip in (("U1.1", "U1"), ("U1.7", "U2")):         # U1.7 is on no net with it: as if nothing had been said
        c = _part("C1", {"1": "+3V3", "2": "GND"}, value="100n", sheet="/b", near=near)
        assert _anchors([_chip("U1", "/a", 40), _chip("U2", "/b"), c])["C1"] == ("decap", chip)


def _buck(*more):
    return [_part("U1", {"1": "GND", "2": ("VIN", "VIN"), "7": "BOOT", "8": "SW", "6": "VCC"}, value="LMR36520", size=3),
            _part("L1", {"1": "SW", "2": "+5V"}, value="10u", size=2.5), _part("C1", {"1": "VIN", "2": "GND"}, value="10u"),
            _part("C2", {"1": "+5V", "2": "GND"}, value="22u"), _part("C3", {"1": "BOOT", "2": "SW"}, value="100n"), *more]


def test_the_bootstrap_cap_is_part_of_the_power_stage():
    """It switches with the coil: held to its pin, and to the regulator's side of the board."""
    parts, stages = _buck(), []
    PL.classify(parts, stages, PL.validate_rules(None))
    c3 = next(p for p in parts if p.ref == "C3")
    assert (c3.role, c3.stage, c3.anchor[1]["num"]) == ("stage", "U1", "7") and c3 in stages[0]["members"]
    lims = [li for li in PL.hard_limits(parts, stages, PL.validate_rules(None)) if li[1] == "C3"]
    assert [(li[0], li[3]) for li in lims] == [("bootstrap cap", "U1")]


def test_a_regulators_own_caps_stay_on_its_side():
    """Its input, output and supply caps make loops that are not to run through vias; another chip's may be below it."""
    parts = [*_buck(_part("C4", {"1": "VCC", "2": "GND"}, value="1u")), _chip("U2", "/b"), _part("C9", {"1": "+3V3", "2": "GND"}, value="100n", sheet="/b")]
    pl = PL.Placer(parts, {"bbox": [0, 0, 40, 40]}, two_sided=True)
    by = {p.ref: p for p in parts}
    by["U1"].side = "bottom"
    assert by["C4"].role == "decap" and pl.sides_of(by["C4"]) == ("bottom",) and pl.sides_of(by["C9"]) == ("top", "bottom")


def test_near_goes_from_the_netlist_to_the_placement(work):
    """The field stands on the symbol and the footprint as REF.number, and that chip is the one the cap hugs."""
    res = ND.design_from_netlist(str(work / "d"), "d", TWO)
    pcb = str(work / "d" / "d.kicad_pcb")
    assert res["erc"]["e"] == 0
    text = "".join(p.read_text(encoding="utf-8") for p in (work / "d").glob("*.kicad_sch"))
    said, = re.findall(r'\(property "Near" "([^"]+)"', text)
    snap = snapshot(load(pcb), pcb)
    assert {f["ref"]: f.get("near") for f in snap["footprints"] if f.get("near")} == {"C4": said}
    pin = load(pcb).FindFootprintByReference("U1").FindPadByNumber(said.split(".")[1])
    assert said.startswith("U1.") and pin.GetNetname() == "+5V"
    where = symbol_places(Path(work / "d" / "d.kicad_sch"))
    assert len({v[0] for v in where.values()}) == 2 and where["C1"][0] == where["U1"][0] != where["U2"][0]
    got = _anchors([PL.Part(f) for f in snap["footprints"]])
    assert [got[c][1] for c in ("C2", "C4", "C5")] == ["U1", "U1", "U2"]


@pytest.mark.parametrize("said,why", [("U9.IN", "no other part U9"), ("C4.1", "no other part C4"), ("U1.OUT", "no net of C4 is on it"),
                                      ("U1.QQ", "U1 has no pin 'QQ'")])
def test_a_near_that_makes_no_sense_is_an_error(said, why):
    errs = ND.check(ND.parse(TWO.replace("NEAR=U1.IN", f"NEAR={said}")))[1]
    assert len(errs) == 1 and why in errs[0], errs


def test_near_may_name_the_part_alone_and_takes_the_supply_pin():
    res, errs = ND.check(d := ND.parse(TWO.replace("NEAR=U1.IN", "NEAR=U1")))
    assert errs == [] and res["nets"]["+5V"].count(d["fields"]["C4"]["Near"]) == 1

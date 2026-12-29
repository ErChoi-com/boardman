"""design_from_netlist takes pins, parts and footprints as a person writes them, and an error says what was meant.

Why: a first netlist for a flash chip, a regulator or a microcontroller used to come back three times: pins had to be
spelled as KiCad stores them (~{WP}/IO_{2}), every unused GPIO listed by hand, and a mistyped part gave 'no symbol'
with nothing near it, followed by an error for each net that part was on. These tests fail if a person's spelling is
refused, if a spelling that could mean two pins is guessed at, if a wildcard hides an unwired supply pin, or if one
mistake is reported twice.
"""
from __future__ import annotations

import pytest

from kicad_mcp.design import netlist_design as N
from kicad_mcp.app import load

FLASH = "U1 Memory_Flash:W25Q32JVSS W25Q32JVSS SOIC8\n"


def _check(text):
    return N.check(N.parse(text))


def _errors(text) -> list[str]:
    return _check(text)[1]


def test_a_pin_answers_to_every_way_of_writing_it():
    """KiCad's own text, without the overbar and subscript, either half of a slashed name, any case, the number."""
    for pin in ("~{WP}/IO_{2}", "WP/IO2", "IO2", "io2", "wp", "3"):
        res, _ = _check(FLASH + f"R1 R 1k 0603\nX: U1.{pin} R1.1\n")
        assert res["nets"]["X"] == ["U1.3", "R1.1"], pin


def test_a_name_that_fits_two_pins_is_asked_about_not_guessed():
    """The two halves of a dual driver both have an IN+: neither is picked."""
    spell = N._spellings(["A/IN", "B/IN", "OUT"])
    assert sorted(spell["IN"]) == ["A/IN", "B/IN"] and spell["OUT"] == ["OUT"]
    errs = []
    pins = N._Pins({"U1": 0}, {"U1": {"1": ["1"], "2": ["2"], "A/IN": ["1"], "B/IN": ["2"]}}, {"U1": {}},
                   {"U1": {}}, errs)
    assert pins.find("U1.in", "X") is None
    assert "A/IN (pin 1) or B/IN (pin 2)" in errs[0] and "number" in errs[0]


def test_an_exact_name_wins_over_a_half_of_another():
    """A pin called just EN is meant by EN, though another is called EN/UVLO."""
    pins = N._Pins({"U1": 0}, {"U1": {"1": ["1"], "2": ["2"], "EN": ["1"], "EN/UVLO": ["2"]}}, {"U1": {}},
                   {"U1": {}}, [])
    assert pins.find("U1.EN", "X") == ["U1.1"]


def test_a_wildcard_takes_the_pins_left_over_and_never_a_supply():
    """NC: U1.* covers the free signal pins only: VCC and GND left open stay an error, a wired pin stays wired."""
    res, errs = _check(FLASH + "R1 R 1k 0603\nCS: U1.CS R1.1\nNC: U1.* R1.2\n")
    assert "U1.1" not in res["nc"] and {"U1.2", "U1.3", "U1.5", "U1.6", "U1.7"} <= set(res["nc"])
    assert len(errs) == 1 and "unconnected 4 GND, 8 VCC (" in errs[0], errs


def test_a_wildcard_written_before_a_named_pin_does_not_take_it():
    """The order of the NC words doesn't matter, nor that of NC and the nets."""
    a, _ = _check(FLASH + "R1 R 1k 0603\nNC: U1.* U1.CS\nQ: U1.IO0 R1.1\n")
    assert "U1.1" in a["nc"] and "U1.5" not in a["nc"] and a["nets"]["Q"][0] == "U1.5"


def test_pins_the_symbol_calls_no_connect_need_no_word():
    """A TSSOP regulator's NC pins are marked by themselves; they no longer have to be listed."""
    lib = "Regulator_Linear:AP2112K-3.3"
    out, _, types, _ = N._symbol_pins(lib, None)
    free = [n for n, t in types.items() if t == "no_connect"]
    assert free, "the symbol has none any more: pick another part"
    res, errs = _check(f"U1 {lib} x SOT23-5\nC1 C 1u 0603\nVIN: U1.VIN U1.EN C1.1\nGND: U1.GND C1.2\nO: U1.VOUT\n")
    assert [f"U1.{n}" for n in free] == res["nc"] and not any("unconnected" in e for e in errs), errs


def test_a_part_without_a_footprint_takes_its_symbols_own():
    """- and a line that stops at the value (fields may follow) both do; a symbol that names none says so."""
    lib = "Regulator_Linear:AMS1117-3.3"
    for line in (f"U1 {lib} AMS1117-3.3 - LCSC=C6186", f"U1 {lib} AMS1117-3.3 LCSC=C6186", f"U1 {lib} AMS1117-3.3"):
        d = N.parse(line)
        assert N.check(d)[0]["parts"]["U1"][2] == "Package_TO_SOT_SMD:SOT-223-3_TabPin2", line
        assert d["fields"].get("U1", {}).get("LCSC") in ("C6186", None)
    assert any("Device:R names no footprint" in e for e in _errors("R1 R 10k -"))


def test_near_names_are_offered_for_parts_and_footprints():
    """A symbol, a library or a footprint that isn't there comes with what it was probably meant to be."""
    say = " | ".join(_errors("U1 LM358 x SOIC8\nU2 Regulator_Linear:AMS1117-33 x SOIC8\n"
                             "U3 Regulator_Linear:AMS1117-3.3 x Package_TO_SOT_SMD:SOT-223-3\n"))
    assert "Amplifier_Operational:LM358" in say
    assert "Regulator_Linear:AMS1117-3.3" in say
    assert "Package_TO_SOT_SMD:SOT-223-3_TabPin2" in say


def test_one_mistake_is_reported_once():
    """A part that isn't there makes one error, not one more for every net it was on; a net that truly has a single
    pin is still an error."""
    errs = _errors("U9 Nope:Missing x SOIC8\nR1 R 1k 0603\nEN: U9.EN R1.1\nOUT: U9.OUT R1.2\n")
    assert len(errs) == 1 and errs[0].startswith("U9:"), errs
    assert any(e == "net LONE: 1 pin" for e in _errors("R1 R 1k 0603\nLONE: R1.1\nNC: R1.2\n"))


def test_unconnected_pins_are_named():
    """The pins left open come with their names, in number order, so the next netlist can wire them."""
    errs = _errors(FLASH + "GND: U1.GND U1.CS\n")
    assert any("2 DO/IO1, 3 WP/IO2, 5 DI/IO0, 6 CLK, 7 HOLD/RESET/IO3, 8 VCC" in e for e in errs), errs


def test_a_wildcard_never_hides_an_open_ground_or_supply():
    """A socket whose GND and VBUS KiCad calls passive, a chip whose supply pins are stacked: both stay errors."""
    usb = "J1 Connector:USB_C_Receptacle_USB2.0_16P USB Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12\n"
    errs = _errors(usb + "R1-R2 R 5.1k 0603\nCC1: J1.CC1 R1.1\nCC2: J1.CC2 R2.1\nG: R1.2 R2.2\nNC: J1.*\n")
    assert len(errs) == 1 and "GND" in errs[0] and "VBUS" in errs[0], errs
    mcu = "U1 MCU_ST_STM32F1:STM32F103C8Tx x LQFP48\nC1 C 1u 0603\n".replace("LQFP48", "Package_QFP:LQFP-48_7x7mm_P0.5mm")
    errs = _errors(mcu + "+3V3: U1.VDD U1.VDDA U1.VBAT C1.1\nGND: U1.VSSA C1.2\nNC: U1.*\n")
    assert len(errs) == 1 and "VSS" in errs[0], errs


def test_supply_pin_names_are_told_from_signals():
    supply = "GND VSS VSSA AVDD VDDIO IOVDD USB_VDD VCC VBUS VBAT VIN VM 3V3 +5V PGND AGND GNDA EP EPAD PowerPAD".split()
    signal = "PA0 GPIO12 EN SWCLK IN+ VREF VOUT FB SHIELD OUT1 VINT_OK TXD CC1 D+ BOOT0 INVERT".split()
    assert [n for n in supply if not N.SUPPLY_PIN.match(n)] == []
    assert [n for n in signal if N.SUPPLY_PIN.match(n)] == ["VINT_OK"]     # asked about once too often: harmless


def test_a_pattern_that_fits_nothing_is_an_error():
    errs = _errors(FLASH + "NC: U1.GPOI* U1.CLK\n")
    assert any("no pin like 'GPOI*'" in e for e in errs), errs


def test_an_active_low_pin_written_without_its_bar_is_said_back():
    """EN tied high on a pin that is really a not-enable: the answer names each such pin, with KiCad's own spelling meant."""
    res, _ = _check(FLASH + "R1-R2 R 1k 0603\nA: U1.CS R1.1\nB: U1.CLK R2.1\n")
    assert res["active_low"] == ["U1.1 (CS)"]
    assert _check(FLASH + "R1 R 1k 0603\nA: U1.~{CS} R1.1\n")[0]["active_low"] == []


def test_a_footprint_where_the_value_belongs_is_refused():
    assert N.parse("T1 Device:Transformer_1P_1S 1:10")["parts"]["T1"][1] == "1:10"     # a ratio is a value
    for line in ("U1 Regulator_Linear:AMS1117-3.3 SOT223", "R1 R 0603", "U1 A:B Package_SO:X LCSC=C1"):
        try:
            N.parse(line)
        except ValueError as e:
            assert "is a footprint" in str(e)
        else:
            raise AssertionError(line)


def test_a_supply_nothing_feeds_is_still_an_erc_error(work):
    """A chip on a net with only a resistor and a capacitor: no flag is put on it, so KiCad says it isn't driven. The
    same net on a connector is fed."""
    net = ("U1 Timer:NE555P NE555P -\nR1 R 1k 0603\nC1 C 1u 0603\nJ1 Connector_Generic:Conn_01x02 x "
           "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical\nCHIP_V: U1.8 U1.4 R1.1 C1.1{0}\n"
           "GND: U1.1 C1.2 J1.2\nDIS: R1.2 U1.7 U1.6 U1.2\nNC: U1.3 U1.5{1}\n")
    r = N.design_from_netlist(str(work / "a"), "a", net.format("", " J1.1"), pcb=False)
    assert r["erc"]["e"] == 1 and "CHIP_V" not in r["flags"] and "U1 Pin 8" in r["erc"]["errors"][0], r
    r = N.design_from_netlist(str(work / "b"), "b", net.format(" J1.1", ""), pcb=False)
    assert r["erc"]["e"] == 0 and "CHIP_V" in r["flags"] and "note" not in r, r
    # the same under a rail's usual name: flagged as ever, but the answer says nothing feeds it
    r = N.design_from_netlist(str(work / "c"), "c", net.format("", " J1.1").replace("CHIP_V", "VCC"), pcb=False)
    assert "VCC" in r["flags"] and "VCC: nothing drawn there feeds it" in r["note"], r


def test_what_a_supply_can_come_in_through():
    """Connectors, coils, diodes, switches, jumpers, fuses, cells; not an LED or a capacitor."""
    for lib in ("Connector_Generic:Conn_01x02", "Connector:Barrel_Jack", "Switch:SW_SPST", "Jumper:SolderJumper_2_Open",
                "Device:L", "Device:D_Schottky", "Device:Fuse", "Device:FerriteBead", "Device:Q_PMOS", "Device:Battery_Cell"):
        assert N.SOURCES.match(lib), lib
    for lib in ("Device:LED", "Device:C", "Device:C_Polarized", "Device:Crystal", "Device:R", "Timer:NE555P"):
        assert not N.SOURCES.match(lib), lib


def test_the_active_low_note_reaches_the_answer(work):
    text = FLASH + "R1-R2 R 1k 0603\nVCC: U1.VCC R1.1\nA: U1.CS R1.2\nGND: U1.GND R2.1\nB: U1.CLK R2.2\nNC: U1.*\n"
    assert N.design_from_netlist(str(work / "a"), "a", text, check_only=True)["active_low"] == ["U1.1 (CS)"]


def test_a_source_of_a_simulation_needs_no_footprint(tmp_path):
    """A small circuit for simulate, drawn from a netlist: KiCad's SPICE sources have no footprint to name, and what one
    feeds is fed: no note about a missing source."""
    text = "V1 Simulation_SPICE:VDC 5\nR1 R 1k 0402\nR2 R 1k 0402\nVIN: V1.1 R1.1\nOUT: R1.2 R2.1\nGND: V1.2 R2.2"
    d = N.design_from_netlist(str(tmp_path / "d"), "d", text, pcb=False)
    assert d["ok"] and not d["erc"]["e"] and "note" not in d, d
    from kicad_mcp.checks.simulate import simulate
    assert abs(simulate(d["sch"], "op")["nodes"]["OUT"] - 2.5) < 1e-6


def test_a_transistors_pins_reach_its_pads(work):
    """NMOS on SOT23 gave a symbol whose pins are called G, D and S; the footprint's pads are 1, 2 and 3, and a buzzer's
    transistor stood on the finished board with nothing joined to it. The word now means the numbered symbol, and a
    part whose pins a footprint has no pads for is refused by name."""
    text = "J1 Connector_Generic:Conn_01x03 x Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical\nQ1 {} x SOT23\n" \
           "A: J1.1 Q1.{}\nB: J1.2 Q1.{}\nGND: J1.3 Q1.{}\n"
    for word, a, b, c in (("NMOS", "G", "D", "S"), ("PMOS", "G", "D", "S"), ("NPN", "B", "C", "E"), ("PNP", "B", "C", "E")):
        N.design_from_netlist(str(work / word), "t", text.format(word, a, b, c))
        q = load(str(work / word / "t.kicad_pcb")).FindFootprintByReference("Q1")
        assert {p.GetNumber(): p.GetNetname().lstrip("/") for p in q.Pads()} == {"1": "A", "2": "GND", "3": "B"}, word
    with pytest.raises(ValueError, match=r"Q1: .*pin D, G, S has no pad on Package_TO_SOT_SMD:SOT-23 \(pads: 1, 2, 3\)"):
        N.design_from_netlist(str(work / "l"), "l", text.format("Device:Q_NMOS", "G", "D", "S"), check_only=True)


@pytest.mark.parametrize("word, fp, want", [
    ("NMOS", "Package_TO_SOT_SMD:TO-252-2", {"1": "A", "2": "B", "3": "GND"}),      # gate, drain, source: the tab is the drain
    ("PMOS", "SOT223", {"1": "A", "2": "B", "3": "GND"}),
    ("NPN", "Package_TO_SOT_THT:TO-220-3_Vertical", {"1": "A", "2": "B", "3": "GND"}),
    ("NMOS", "Package_TO_SOT_SMD:SOT-323_SC-70", {"1": "A", "2": "GND", "3": "B"})])
def test_a_transistors_word_goes_by_its_package(work, word, fp, want):
    a, b, c = "GDS" if word != "NPN" else "BCE"
    text = f"J1 Connector_Generic:Conn_01x03 x Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical\nQ1 {word} x {fp}\n" \
           f"A: J1.1 Q1.{a}\nB: J1.2 Q1.{b}\nGND: J1.3 Q1.{c}\n"
    N.design_from_netlist(str(work / "t"), "t", text)
    q = load(str(work / "t" / "t.kicad_pcb")).FindFootprintByReference("Q1")
    assert {p.GetNumber(): p.GetNetname().lstrip("/") for p in q.Pads() if p.GetNumber()} == want
    with pytest.raises(ValueError, match=f"Q1: {word} on SOIC-8.*differs from part to part"):
        N.design_from_netlist(str(work / "s"), "s", text.replace(fp, "SOIC8"), check_only=True)


def test_pins_that_stand_in_one_place_have_their_pads(work):
    """KiCad 10 writes the ESP32 module's ground pins as one, [1,15,38,39]: four pads, all joined, none missing."""
    assert N._one_by_one("[1,15,38-40]") == ["1", "15", "38", "39", "40"] and N._one_by_one("[A1-A3,B2]") == ["A1", "A2", "A3", "B2"]
    assert N._one_by_one("7") == ["7"]
    text = "U1 RF_Module:ESP32-WROOM-32E x -\nJ1 Connector_Generic:Conn_01x02 x Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical\n" \
           "GND: U1.GND J1.1\n+3V3: U1.VDD J1.2\nNC: U1.*\n"
    N.design_from_netlist(str(work / "e"), "e", text)
    u = load(str(work / "e" / "e.kicad_pcb")).FindFootprintByReference("U1")
    assert {p.GetNumber() for p in u.Pads() if p.GetNetname() == "GND"} >= {"1", "15", "38", "39"}


@pytest.mark.parametrize("fp", ["TO-252-3_TabPin4", "TO-263-3_TabPin4", "SOT-223", "TO-252-2_TabPin1"])
def test_a_tab_with_another_number_than_two_is_refused(work, fp):
    """The tab is the drain; numbered 4 it was left joined to nothing, and nobody was told."""
    text = f"J1 Connector_Generic:Conn_01x03 x Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical\n" \
           f"Q1 NMOS x Package_TO_SOT_SMD:{fp}\nA: J1.1 Q1.G\nB: J1.2 Q1.D\nGND: J1.3 Q1.S\n"
    with pytest.raises(ValueError, match="Q1: NMOS on .*the drain.*TabPin2"):
        N.design_from_netlist(str(work / "t"), "t", text, check_only=True)

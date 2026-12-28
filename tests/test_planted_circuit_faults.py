"""One mistake put into a sound circuit fails the check that is there for it and names the part; the sound circuit,
and its cousins that only look wrong, pass.

Each mistake here once ended as "No problems found": a catch diode the wrong way round or left out, a flyback diode
the wrong way round (and a right one taken for a fuse-like link that carries the motor's current), 12 V behind a fuse
on a 3.3 V chip, a regulator's output on ground, a 1.8 V part on +3V3, a crystal across itself, an LED or a base with no
resistor, two like chips at one I2C address. The circuits are written as a netlist, drawn by design_from_netlist and read back through KiCad, as a user's are.
"""
from __future__ import annotations

import json

from quality import properties as P

import kicad_mcp  # noqa: F401
from kicad_mcp.checks import check_voltages as CV
from kicad_mcp.checks import design_check as D
from kicad_mcp.checks import stress as ST
from kicad_mcp.design.netlist_design import design_from_netlist

_2 = "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"
_n = [0]


def _draw(work, netlist: str, intent: dict) -> str:
    _n[0] += 1
    name = f"d{_n[0]}"
    return design_from_netlist(str(work / name), name, netlist + f"\nintent {json.dumps(intent)}\n", pcb=False)["sch"]


def _bad(out: dict) -> list[str]:
    """What fails in a check's answer, each with its part."""
    return [f"{f['part']} {f['check']}: {f['formula']}" for f in out["findings"] if not f["ok"]] + \
        [f"{n['part']} {n['check']}: {n['why']}" for n in out["needs"] if n.get("power_path")]


# ----------------------------------------------------------------------------- diodes that must block

_BUCK = """J1 Connector_Generic:Conn_01x02 IN {h}
J2 Connector_Generic:Conn_01x02 OUT {h}
{switch}
C1 CP "220u 35V" Capacitor_SMD:CP_Elec_10x10.5
L1 L 33u Inductor_SMD:L_12x12mm_H8mm
C3 CP "330u 16V" Capacitor_SMD:CP_Elec_10x10.5
{diode}
+12V: J1.1 C1.1 {vin}
GND: J1.2 J2.2 C1.2 C3.2 {gnd} {low}
SW: {sw} L1.1 {node}
+5V: L1.2 C3.1 J2.1 {fb}
{more}"""
_CHIP = {"switch": "U1 Regulator_Switching:LM2596S-5 LM2596S-5 -", "vin": "U1.VIN", "gnd": "U1.GND U1.5", "sw": "U1.OUT", "fb": "U1.FB", "more": ""}
_PARTS = {"switch": "Q1 Transistor_FET:AO3401A AO3401A SOT23\nR9 R 10k 0603", "vin": "Q1.S R9.1", "gnd": "", "sw": "Q1.D",
          "fb": "", "more": "G: Q1.G R9.2 TP1.1\n"}


def _buck(c) -> str:
    how = {"right": ("D1 DS SS34 SMA", "D1.A", "D1.K"), "reversed": ("D1 DS SS34 SMA", "D1.K", "D1.A"), "missing": ("", "", "")}
    diode, low, node = how[c["diode"]]
    kind = _CHIP if c["chip"] else _PARTS
    text = _BUCK.format(h=_2, diode=diode, low=low, node=node, **kind)
    return text if c["chip"] else text.replace("\nL1 L", "\nTP1 TP PWM TP1\nL1 L", 1)


def test_a_catch_diode_must_block(work):
    """Catches a buck whose catch diode shorts the input (cathode on ground) or isn't there; it used to be judged by
    its current alone, the same either way round."""
    ratings = {"L1": {"isat": 4.5, "irms": 4}, "C1": {"ripple_a": 1.2}, "C3": {"ripple_a": 1},
               "Q1": {"kind": "buck", "fsw": 150e3, "eff": 0.85, "vgs_drive": 5, "i_max": 4, "vds_max": 30, "vgs_max": 12, "rds_on": 0.05,
                      "tj_max": 150}}

    def check(c):
        parts = {r: d for r, d in ratings.items() if r != "Q1" or not c["chip"]}
        out = ST.check_stress(_draw(work, _buck(c), {"rails": {"+12V": 12, "+5V": 5}, "loads": {"+5V": c["amps"], "+12V": 0},
                                                     "nets": {} if c["chip"] else {"G": [0, 12]}, "parts": parts}))
        assert not _bad(out), _bad(out)
        assert [f["ok"] for f in out["findings"] if f["check"] == "diode_polarity"] == [True] or not c["chip"], out["findings"]

    def gen(rng):
        chip = rng.choice([True, True, False])
        return {"chip": chip, "amps": rng.choice([0.3, 1.0]), "diode": "right", "wrong": rng.choice(["reversed", "missing"]) if chip else "reversed"}
    P.catches(check, gen, break_it=lambda c: {**c, "diode": c["wrong"]},
              named=lambda c: ["U1" if c["diode"] == "missing" else "D1", "catch" if c["diode"] == "missing" else "wrong way round"], seeds=range(3))


_MOTOR = """J1 Connector_Generic:Conn_01x02 IN {h}
J2 Connector_Generic:Conn_01x02 MOTOR {h}
J3 Connector_Generic:Conn_01x02 CTRL {h}
Q1 {q}
D1 DS SS34 SMA
R1 R 1k 0603
R2 R 100k 0603
{shunt}
+12V: J1.1 J2.1 D1.{rail}
GND: J1.2 R2.2 J3.2 {ground}
MOT: Q1.{drain} D1.{low} J2.2
CTRL: J3.1 R1.1
G: R1.2 Q1.{gate} R2.1
"""


def test_a_flyback_diode_must_block_and_carries_no_steady_current(work):
    """Catches a flyback diode that shorts the supply through its transistor, and the false alarm that made people waive
    the right one: 2.7 A of motor current counted as if it ran through the diode."""
    def check(c):
        fet = c["q"] == "fet"
        text = _MOTOR.format(h=_2, q="Transistor_FET:AO3400A AO3400A SOT23" if fet else "Transistor_BJT:TIP120 TIP120 -", drain="D" if fet else "C",
                             gate="G" if fet else "B", rail="A" if c["reversed"] else "K", low="K" if c["reversed"] else "A",
                             shunt="R3 R 50m 2512" if c["shunt"] else "", ground=("R3.2\nCS: R3.1 " if c["shunt"] else "") + f"Q1.{'S' if fet else 'E'}")
        out = ST.check_stress(_draw(work, text, {"rails": {"+12V": 12}, "loads": {"+12V": 2.7}, "nets": {"CTRL": [0, 5]}}))
        assert not _bad(out), _bad(out)
        assert not [f for f in out["findings"] if f["part"] == "D1" and f["check"] in ("link_current", "link_heat")]
    P.catches(check, lambda rng: {"q": rng.choice(["fet", "bjt"]), "shunt": rng.random() < 0.5, "reversed": False},
              break_it=lambda c: {**c, "reversed": True}, named=lambda c: ["D1", "wrong way round"], seeds=range(3))


def test_a_boosts_diode_is_still_a_link(work):
    """Catches a flyback rule wide enough to swallow a boost converter's diode, which carries the whole output current
    (here 2.7 A in a 3 A part, over its derated 2.4 A) although its anode is on a low-side transistor too."""
    text = f"""J1 Connector_Generic:Conn_01x02 IN {_2}
J2 Connector_Generic:Conn_01x02 OUT {_2}
TP1 TP PWM TP1
Q1 Transistor_FET:AO3400A AO3400A SOT23
D1 DS SS34 SMA
L1 L 33u Inductor_SMD:L_12x12mm_H8mm
+5V: J1.1 L1.1
SW: L1.2 Q1.D D1.A
+12V: D1.K J2.1
GND: J1.2 J2.2 Q1.S
G: Q1.G TP1.1
"""
    out = ST.check_stress(_draw(work, text, {"rails": {"+5V": 5, "+12V": 12}, "sources": ["+5V"], "loads": {"+12V": 2.7, "+5V": 0},
                                             "nets": {"G": [0, 5]}}))
    assert any(f["part"] == "D1" and f["check"] == "link_current" and not f["ok"] for f in out["findings"]), out["findings"]


def test_a_diode_from_a_rail_to_ground_must_block(work):
    """Catches a reverse-polarity diode across the input, or a zener on a rail, that conducts from the supply into ground."""
    def check(c):
        text = f"""J1 Connector_Generic:Conn_01x02 IN {_2}
F1 F "2A 24V" 1206
D1 {c['part']}
C1 C "1u 50V" 0805
+12V: J1.1 F1.1
VIN: F1.2 C1.1 D1.{'AK'[not c['reversed']]}
GND: J1.2 C1.2 D1.{'AK'[c['reversed']]}
"""
        out = ST.check_stress(_draw(work, text, {"rails": {"+12V": 12}, "loads": {"+12V": 0.5}, "parts": {"D1": {"vrwm": 15}}}))
        assert not _bad(out), _bad(out)
    P.catches(check, lambda rng: {"part": rng.choice(["D 1N4007 SMA", "Device:D_Zener BZT52C15 Diode_SMD:D_SOD-123", "Device:D_Zener SMAJ15A SMA"]),
                                  "reversed": False},
              break_it=lambda c: {**c, "reversed": True}, named=lambda c: ["D1", "a short"], seeds=range(3))


# ----------------------------------------------------------------------------- voltages and parts

def _violations(out: dict) -> list[str]:
    return [f"{v['check']}: {v.get('pin') or v.get('part')}: {v.get('why', '')}" for v in out["violations"]]


_MCU = """J1 Connector_Generic:Conn_01x02 IN {h}
J2 Connector_Generic:Conn_01x02 IN3 {h}
{link}
{link2}
U2 MCU_Microchip_ATtiny:ATtiny85-20S ATtiny85-20S -
R1 R 100k 0603
R2 R 10k 0603
C1 C "1u 50V" 0805
+12V: J1.1 {a}.1
{mid}
VIN: {b}.2 C1.1 R1.1 {pin}
SENSE: R1.2 R2.1 U2.3
+3V3: J2.1 U2.VCC
GND: J1.2 J2.2 U2.GND C1.2 R2.2
NC: U2.1 U2.5 U2.6 U2.7 {nc}
"""


def test_what_a_closed_link_joins_to_a_rail_has_its_voltage(work):
    """12 V reaches a 3.3 V chip's pin through a fuse, a bead, 0 ohm or two of them in a row. Catches: a two-way pin taken to set
    that net, so its voltage was unknown and the voltages section passed; a divider from it, which is sound, failed or left unknown."""
    links = {"fuse": 'F "2A 24V" 1206', "bead": "FB 600R 0805", "jumper": "R 0 0805"}

    def check(c):
        refs = [{"fuse": "F", "bead": "FB", "jumper": "R"}[k] + str(8 + i) for i, k in enumerate(c["links"])]
        text = _MCU.format(h=_2, link=f"{refs[0]} {links[c['links'][0]]}", link2=f"{refs[1]} {links[c['links'][1]]}" if len(refs) > 1 else "",
                           a=refs[0], b=refs[-1], mid=f"MIDDLE: {refs[0]}.2 {refs[-1]}.1" if len(refs) > 1 else "",
                           pin="U2.2" if c["on_pin"] else "", nc="" if c["on_pin"] else "U2.2")
        sch = _draw(work, text, {"rails": {"+12V": 12, "+3V3": 3.3}, "loads": {"+12V": 0, "+3V3": 0}})
        assert not [n for n in ST.check_stress(sch)["needs"] if "is not a resistance" in n["why"]], "0 ohm has no power to judge"
        out = CV.check_voltages(sch)
        assert abs(out["nets"]["VIN"] - 12) < 0.01, out["unknown"]
        assert not out["violations"], _violations(out)
    P.catches(check, lambda rng: {"links": rng.sample(sorted(links), rng.choice([1, 2])), "on_pin": False}, break_it=lambda c: {**c, "on_pin": True},
              named=lambda c: ["above_supply: U2.2", "12 V on a chip powered at 3.3 V"], seeds=range(3))


def test_a_pin_pulled_above_its_chips_supply_is_named_until_the_intent_says_it_may(work):
    """An open-drain line pulled up to 5 V on a 3.3 V chip. Catches: passed in silence because the pin could drive the net itself; and a
    failure, or no way to settle it, where the chip's inputs take 5 V."""
    def sch(rail):
        return _draw(work, f"""J1 Connector_Generic:Conn_01x02 IN {_2}
J2 Connector_Generic:Conn_01x02 IN3 {_2}
U2 MCU_Microchip_ATtiny:ATtiny85-20S ATtiny85-20S -
C1 C 100n 0603
R1 R 10k 0603
+5V: J1.1 C1.1 {"R1.1" if rail == "+5V" else ""}
+3V3: J2.1 U2.VCC {"R1.1" if rail == "+3V3" else ""}
LINE: R1.2 U2.2
GND: J1.2 J2.2 U2.GND C1.2
NC: U2.1 U2.3 U2.5 U2.6 U2.7
""", {"rails": {"+5V": 5, "+3V3": 3.3}})

    def said(path, **parts):
        sec = D.check_board(path, {"rails": {"+5V": 5, "+3V3": 3.3}, "parts": parts}, skip=["erc", "design", "worst_case", "stress", "signals", "analog", "drawing"])
        return sec["sections"]["voltages"]
    five = sch("+5V")
    got = said(five)
    assert got["status"] == "partly checked" and "rises to 5 V" in got["why"] and "parts.U2.vin_max" in got["why"], got
    assert said(five, U2={"vin_max": 5.5})["status"] == "passed"
    assert said(sch("+3V3"))["status"] == "passed"


_LDO = """J1 Connector_Generic:Conn_01x02 IN {h}
J2 Connector_Generic:Conn_01x02 OUT {h}
U1 {sym} {value} -
C1 C "10u 16V" 1206
C2 C "10u 16V" 1206
+5V: J1.1 C1.1 {vin}
GND: J1.2 J2.2 U1.GND C1.2 C2.2 {short}
{rail}: C2.1 J2.1 {out}
"""


def _ldo(c) -> str:
    vin, out = {"AMS1117": ("U1.VI", "U1.VO"), "AP2112K": ("U1.VIN U1.EN", "U1.VOUT")}[c["part"].split("-")[0]]
    text = _LDO.format(h=_2, sym=f"Regulator_Linear:{c['symbol']}", value=c["part"], vin=vin, short=out if c["shorted"] else "", rail=c["rail"],
                       out="" if c["shorted"] else out)
    return text + ("NC: U1.NC\n" if c["part"].startswith("AP2112K") else "")


def test_a_regulators_output_on_ground_fails(work):
    """Catches: an output pin tied to ground left out of the voltage rules like a supply pin, so a shorted regulator passed."""
    def check(c):
        out = CV.check_voltages(_draw(work, _ldo(c), {"rails": {"+5V": 5, c["rail"]: 3.3}}))
        assert not out["violations"], _violations(out)
    P.catches(check, lambda rng: {"part": (p := rng.choice(["AMS1117-3.3", "AP2112K-3.3"])), "symbol": p, "rail": "+3V3", "shorted": False},
              break_it=lambda c: {**c, "shorted": True}, named=lambda c: ["output_grounded: U1", "shorted"], seeds=range(2))


def test_a_fixed_regulator_is_held_against_its_rail(work):
    """Catches: the voltage in a fixed part's number never compared with the rail it feeds (a 1.8 V part on +3V3 passed), or read from
    the symbol where the Value names another version."""
    def check(c):
        out = D.check_design(_draw(work, _ldo(c), {"rails": {"+5V": 5}}))
        assert not _bad(out), _bad(out)
        assert [f["value"] for f in out["findings"]] == [float(c["part"].split("-")[1])]

    def gen(rng):
        maker = rng.choice(["AMS1117", "AP2112K"])
        v = rng.choice(["1.8", "2.5", "3.3"])
        return {"part": f"{maker}-{v}", "symbol": f"{maker}-{rng.choice([v, '3.3'])}", "rail": "+" + v.replace(".", "V"), "shorted": False}
    P.catches(check, gen, break_it=lambda c: {**c, "rail": "+3V3" if c["rail"] != "+3V3" else "+2V5"},
              named=lambda c: ["U1 regulator_output", f"fixed {c['part'].split('-')[1]} V"], seeds=range(3))


def test_a_fixed_regulator_lifted_by_its_ground_pin_is_not_held_against_its_number(work):
    """A 78xx with resistors, a diode or an LED in its ground lead gives more than its number says. Catches: L7805 with 470 / 240 ohm to +8V failed as the
    wrong part; and the check gone for one that does stand on ground, or passing a lifted one as checked."""
    lifts = {"resistors": ("R1 R 240 0603\nR2 R 470 0603", "R1.1", "R1.2 R2.1", "R2.2"), "LED": ("D1 LED red 0603", "", "D1.A", "D1.K"),
             "diode": ("D1 Diode:1N4148W 1N4148W Diode_SMD:D_SOD-123", "", "D1.A", "D1.K")}

    def judged(c):
        parts, top, mid, low = lifts[c["lift"]] if c["lift"] else ("", "", "", "U1.GND")
        out = D.check_design(_draw(work, f"""J1 Connector_Generic:Conn_01x02 IN {_2}
J2 Connector_Generic:Conn_01x02 OUT {_2}
U1 Regulator_Linear:L78{c['volts']:02d} L78{c['volts']:02d} Package_TO_SOT_THT:TO-220-3_Vertical
{parts}
+24V: J1.1 U1.IN
GND: J1.2 J2.2 {low}
RAIL: J2.1 U1.OUT {top}
{'LIFT: U1.GND ' + mid if c['lift'] else ''}
""", {"rails": {"+24V": 24, "RAIL": c["rail"]}}))
        return [f["ok"] for f in out["findings"] if f["check"] == "regulator_output"], [n["why"] for n in out["needs"] if n["check"] == "regulator_output"]

    def holds(c, out):
        found, why = out
        if c["lift"]:
            assert not found and len(why) == 1 and "LIFT" in why[0] and "not on ground" in why[0], out
        else:
            assert found == [c["rail"] == c["volts"]] and not why, out
    todo = [None, *lifts, None]
    P.postcondition(judged, lambda rng: {"lift": todo.pop(), "volts": (v := rng.choice([5, 12])), "rail": v + rng.choice([0, 0.7, 2.1, 3])}, holds, seeds=range(5))


# ----------------------------------------------------------------------------- crystals, LEDs, bases, addresses

_LOGIC = """J1 Connector_Generic:Conn_01x02 IN {h}
U1 MCU_Microchip_ATtiny:ATtiny85-20S ATtiny85-20S -
Y1 Y "8MHz 18pF" Crystal:Crystal_SMD_HC49-SD
C1 C 27p 0603
C2 C 27p 0603
D1 LED red 0603
Q1 {q} -
D2 LED green 0603
R1 R 470 0603
R2 R 1k 0603
R3 R 470 0603
R4 R 4.7k 0603
R5 R 4.7k 0603
U2 Sensor_Temperature:LM75B LM75B Package_SO:SOIC-8_3.9x4.9mm_P1.27mm
U3 Sensor_Temperature:LM75B LM75B Package_SO:SOIC-8_3.9x4.9mm_P1.27mm
+3V3: J1.1 U1.VCC U2.8 U3.8 R1.1 R3.1 R4.1 R5.1 {high}
GND: J1.2 U1.GND C1.2 C2.2 D1.K Q1.E U2.GND U3.GND U2.A0 U2.A1 U2.A2 U3.A1 U3.A2 {low}
XI: U1.2 Y1.1 C1.1 {xi}
{xo}
{led}
COL: Q1.C D2.K
D2A: R3.2 D2.A
{base}
SDA: U1.5 U2.SDA U3.SDA R4.2
SCL: U1.7 U2.SCL U3.SCL R5.2
NC: U1.1 U2.3 U3.3 {nc}
"""


def _logic(wrong: str | None, q: str) -> str:
    return _LOGIC.format(
        h=_2, q=q, high=("D1.A R1.2 " if wrong == "led" else "") + ("" if wrong == "address" else "U3.A0"), low="U3.A0" if wrong == "address" else "",
        xi="Y1.2 C2.1" if wrong == "crystal" else "", xo="" if wrong == "crystal" else "XO: U1.3 Y1.2 C2.1", nc="U1.3" if wrong == "crystal" else "",
        led="" if wrong == "led" else "D1A: R1.2 D1.A",
        base="DRIVE: U1.6 R2.1 R2.2 Q1.B" if wrong == "base" else "DRIVE: U1.6 R2.1\nBASE: R2.2 Q1.B")


def test_parts_that_can_not_work_as_drawn_fail(work):
    """Catches, one at a time: a crystal with both pins on one net dropped from the answer, so the design passed; an LED straight
    across a rail and a base straight on a pin that drives it, each a warning or nothing; two LM75B at one address. The sound
    board has the same parts, with A0 of the two sensors held apart."""
    named = {"crystal": ["Y1 crystal_short", "XI"], "led": ["D1 led_current", "resistor in series"],
             "base": ["Q1 base_current", "U1.6"], "address": ["i2c_address", "U2 and U3", "one address"]}
    todo = sorted(named)

    def check(c):
        out = D.check_design(_draw(work, _logic(c["wrong"], c["q"]), {"rails": {"+3V3": 3.3}}))
        assert not _bad(out), _bad(out)

    def gen(rng):
        return {"wrong": None, "next": todo.pop() if todo else rng.choice(sorted(named)), "q": rng.choice(["Transistor_BJT:BC817 BC817", "Transistor_BJT:MMBT3904 MMBT3904"])}
    P.catches(check, gen, break_it=lambda c: {**c, "wrong": c["next"]}, named=lambda c: named[c["wrong"]], seeds=range(4))


def test_what_only_looks_like_those_mistakes_passes(work):
    """A transistor with its resistor inside, one that follows the pin with its load at the emitter, and one pulled up through a resistor
    by an open-drain pin; two sensors kept apart by their XSHUT pins; an LED made for the rail it is on. Catches: false alarms on circuits that are used every day."""
    out = D.check_design(_draw(work, f"""J1 Connector_Generic:Conn_01x02 IN {_2}
U1 MCU_Microchip_ATtiny:ATtiny85-20S ATtiny85-20S -
Q1 Transistor_BJT:DTC114E DTC114E Package_TO_SOT_SMD:SOT-23
Q2 Transistor_BJT:MMBT3904 MMBT3904 -
R2 R 1k 0603
U4 Sensor_Distance:VL53L0CXV0DH1 VL53L0CXV0DH1 -
U5 Sensor_Distance:VL53L0CXV0DH1 VL53L0CXV0DH1 -
D1 LED "red 3.3V" 0603
R4 R 4.7k 0603
R5 R 4.7k 0603
+3V3: J1.1 U1.VCC Q1.C Q2.C R4.1 R5.1 U4.AVDD U4.AVDDVCSEL U5.AVDD U5.AVDDVCSEL D1.A
GND: J1.2 U1.GND Q1.E R2.2 U4.AVSSVCSEL U4.GND U5.AVSSVCSEL U5.GND D1.K
INB: U1.6 Q1.B
FOLLOW: U1.3 Q2.B
LOAD: Q2.E R2.1
SDA: U1.5 U4.SDA U5.SDA R4.2
SCL: U1.7 U4.SCL U5.SCL R5.2
X1: U1.2 U4.XSHUT
X2: U1.1 U5.XSHUT
NC: U4.GPIO1 U5.GPIO1 U4.DNC U5.DNC
""", {"rails": {"+3V3": 3.3}}))
    assert not _bad(out), _bad(out)

"""stress._dc_parts: each simulated part's DC current against its rating, on circuits written by hand and
solved by ngspice (the reference), with a stand-in board (parts, pins, intent) in place of a schematic.

Each check must end passed, failed or not checked (verdict.py), and each must be able to fail:
  an LED driven past its if_max, a part past its p_max, a connector pin past its i_pin, and a result
  whose currents do not add up (a resistor read at another value than the one that ran)."""
from __future__ import annotations

import tempfile
from pathlib import Path
from types import SimpleNamespace as NS

import kicad_mcp  # noqa: F401
from kicad_mcp import check_voltages as CV
from kicad_mcp import simulate as SIM
from kicad_mcp import stress as ST

LED_CIRCUIT = ["VRAIL1 vcc 0 DC 5", "R1 vcc a 100", "D1 a 0 led", ".model led D(IS=1e-19 N=2 RS=5)"]


class _Board:
    """What _dc_parts reads of design_check._Board."""
    def __init__(self, parts, pins, it_parts=None, rails=None):
        self.parts, self.pins, self.path, self.nets = parts, pins, "unused.kicad_sch", {}
        self.it = {"parts": it_parts or {}, "rails": rails or {"vcc": (5.0, 4.75, 5.25)}, "derating": {},
                   "ambient_c_max": None}

    def ground(self, net):
        return net in ("GND", "0")

    def rail(self, net):
        return 5.0 if net == "vcc" else None


def _run(monkeypatch, netlist, board, rail_amps=0.0, power_nets=("vcc",)):
    """_dc_parts with check_voltages replaced by one ngspice op on the hand-written netlist."""
    def fake_check(path, rails=None, then=None, **k):
        with tempfile.TemporaryDirectory() as d:
            vecs = SIM._run_worker([".title t"] + netlist + [".options rshunt=1e12", ".end"], "op", Path(d), 60)["vectors"]
            then({"netlist": netlist, "vecs": vecs}, Path(d))
        return {}
    monkeypatch.setattr(CV, "_check_voltages", fake_check)
    comp = frozenset(power_nets)
    tree = NS(comp_of={n: comp for n in power_nets}, power={comp}, supply=lambda c: list(power_nets))
    monkeypatch.setattr(ST, "_Tree", lambda b, nominal=False: tree)
    monkeypatch.setattr(ST, "_power", lambda t: {"rails": {"vcc": {"v": 5.0, "i_a": rail_amps}}})
    run = ST._Run(board)
    out = run._dc_parts(tree)
    return run, out


def _led_board(if_max=None):
    parts = {"R1": {"value": "100", "lib": "Device:R"}, "D1": {"value": "Red", "lib": "Device:LED"}}
    pins = {"R1": {"1": "vcc", "2": "a"}, "D1": {"1": "0", "2": "a"}}
    return _Board(parts, pins, {"D1": {"if_max": if_max}} if if_max is not None else {})


def test_led_current_within_rating_passes_and_matches_ohms_law(monkeypatch):
    run, out = _run(monkeypatch, LED_CIRCUIT, _led_board(if_max=0.05))
    i = out["currents"]["D1"]
    assert abs(i - out["currents"]["R1"]) <= 1e-9 + 1e-6 * abs(i)          # one loop: the same current
    assert 0.01 < i < 0.03, i                                               # (5 V - Vf) / 100 Ω
    assert out["checks"]["diode_forward"]["status"] == "passed", out["checks"]
    assert out["checks"]["kcl"]["status"] == "passed", out["checks"]


def test_led_over_its_rating_fails(monkeypatch):
    run, out = _run(monkeypatch, LED_CIRCUIT, _led_board(if_max=0.01))
    assert out["checks"]["diode_forward"]["status"] == "failed"
    assert any(f["check"] == "diode_forward" and not f["ok"] for f in run.findings)


def test_led_with_no_rating_is_not_checked_not_passed(monkeypatch):
    run, out = _run(monkeypatch, LED_CIRCUIT, _led_board())
    v = out["checks"]["diode_forward"]
    assert v["status"] == "not checked" and v["passed"] is None and "if_max" in v["why"], v


def test_parallel_leds_are_not_checked_rather_than_guessed(monkeypatch):
    netlist = LED_CIRCUIT + ["D2 a 0 led"]
    b = _led_board(if_max=0.05)
    b.parts["D2"], b.pins["D2"] = {"value": "Red", "lib": "Device:LED"}, {"1": "0", "2": "a"}
    b.it["parts"]["D2"] = {"if_max": 0.05}
    run, out = _run(monkeypatch, netlist, b)
    v = out["checks"]["diode_forward"]
    assert v["status"] == "not checked" and "D1" in v["why"] and "D2" in v["why"], v


def test_currents_that_do_not_add_up_fail(monkeypatch):
    """The netlist dc_currents reads says R1 is 120 Ω, but ngspice ran 100 Ω: node a no longer adds up."""
    ran = LED_CIRCUIT
    read = [ln.replace("R1 vcc a 100", "R1 vcc a 120") for ln in LED_CIRCUIT] + ["R9 a 0 1k"]
    ran = ran + ["R9 a 0 1k"]

    def fake_check(path, rails=None, then=None, **k):
        with tempfile.TemporaryDirectory() as d:
            vecs = SIM._run_worker([".title t"] + ran + [".end"], "op", Path(d), 60)["vectors"]
            then({"netlist": read, "vecs": vecs}, Path(d))
    monkeypatch.setattr(CV, "_check_voltages", fake_check)
    comp = frozenset(["vcc"])
    tree = NS(comp_of={"vcc": comp}, power={comp}, supply=lambda c: ["vcc"])
    monkeypatch.setattr(ST, "_Tree", lambda b, nominal=False: tree)
    monkeypatch.setattr(ST, "_power", lambda t: {"rails": {}})
    b = _led_board(if_max=0.05)
    b.parts["R9"], b.pins["R9"] = {"value": "1k", "lib": "Device:R"}, {"1": "a", "2": "0"}
    run = ST._Run(b)
    out = run._dc_parts(tree)
    # vcc meets the rail source (its branch current, as ran) and R1 (Ohm's law at 120 Ω, as read): every
    # current there is known without Kirchhoff, so it is a test node, and it does not add up
    assert out["checks"]["kcl"]["status"] == "failed", out["checks"]
    bad = [f for f in run.findings if f["check"] == "kcl"]
    assert [f["part"] for f in bad] == ["vcc"] and not bad[0]["ok"], bad
    assert out["overall"]["status"] == "failed"


def test_a_connector_pin_over_its_rating_fails_and_without_one_is_not_checked(monkeypatch):
    parts = {"J1": {"value": "Conn_01x02", "lib": "Connector:Conn_01x02"}, "R1": {"value": "10", "lib": "Device:R"}}
    pins = {"J1": {"1": "vcc", "2": "GND"}, "R1": {"1": "vcc", "2": "GND"}}
    netlist = ["VRAIL1 vcc 0 DC 5", "R1 vcc 0 10"]
    run, out = _run(monkeypatch, netlist, _Board(parts, pins, {"J1": {"i_pin": 1.0}}), rail_amps=0.5)
    assert out["checks"]["connector_pin"]["status"] == "passed", out["checks"]
    run, out = _run(monkeypatch, netlist, _Board(parts, pins, {"J1": {"i_pin": 0.5}}), rail_amps=0.5)
    assert out["checks"]["connector_pin"]["status"] == "failed", out["checks"]    # 0.5 A > 0.5 A × 0.8
    run, out = _run(monkeypatch, netlist, _Board(parts, pins), rail_amps=0.5)
    assert out["checks"]["connector_pin"]["status"] == "not checked", out["checks"]


def test_part_power_over_p_max_fails_and_resistors_and_diodes_are_left_to_their_own_checks(monkeypatch):
    """F1, a two-pin subcircuit (a fuse modelled as 10 Ω), carries 5 V / 110 Ω = 45 mA and drops 0.45 V:
    about 20 mW. A 10 mW p_max fails, 1 W passes. R1's and D1's p_max are not judged here: resistor_power
    and diode_forward do that."""
    net = ["VRAIL1 vcc 0 DC 5", "XF1 vcc f fuse", "R1 f 0 100", "VRAIL2 v2 0 DC 3", "R2 v2 d 100", "D1 d 0 led",
           ".subckt fuse a b", "Rf a b 10", ".ends", ".model led D(IS=1e-19 N=2 RS=5)"]
    parts = {"F1": {"value": "fuse", "lib": "Device:Fuse"}, "R1": {"value": "100", "lib": "Device:R"},
             "R2": {"value": "100", "lib": "Device:R"}, "D1": {"value": "Red", "lib": "Device:LED"}}
    pins = {"F1": {"1": "vcc", "2": "f"}, "R1": {"1": "f", "2": "0"}, "R2": {"1": "v2", "2": "d"},
            "D1": {"1": "0", "2": "d"}}
    for p_max, want in ((0.01, "failed"), (1.0, "passed")):
        b = _Board(parts, pins, {"F1": {"p_max": p_max}, "R1": {"p_max": 1e-6}, "D1": {"p_max": 1e-6}})
        run, out = _run(monkeypatch, net, b)
        assert out["checks"]["part_power"]["status"] == want, out["checks"]
        assert {f["part"] for f in run.findings if f["check"] == "part_power"} == {"F1"}


def test_an_unknown_diode_names_the_parts_that_leave_it_unknown(monkeypatch):
    """A flyback diode across a motor with no model: its current is unknown because of M1, and says so."""
    b = _led_board(if_max=0.05)
    b.parts["D3"], b.pins["D3"] = {"value": "B5819W", "lib": "Device:D_Schottky"}, {"1": "vcc", "2": "m"}
    b.parts["M1"], b.pins["M1"] = {"value": "Motor", "lib": "Motor:Motor_DC"}, {"1": "vcc", "2": "m"}
    b.it["parts"]["D3"] = {"if_avg": 1.0}
    b.nets = {"vcc": [("R1", "1"), ("D3", "1"), ("M1", "1")], "m": [("D3", "2"), ("M1", "2")]}
    run, out = _run(monkeypatch, LED_CIRCUIT, b)
    why = out["checks"]["diode_forward"]["why"]
    assert "D3: its current is not known: it shares a net with M1, not simulated" in why, why


def test_a_dual_diode_subcircuit_is_not_checked_not_a_crash(monkeypatch):
    """A three-pin diode part (BAV99 as a subcircuit) has no one forward current."""
    net = ["VRAIL1 vcc 0 DC 5", "R1 vcc a 1k", "R2 vcc c 1k", "XD1 a c 0 dual",
           ".subckt dual a1 a2 k", "Da a1 k dm", "Db a2 k dm", ".ends", ".model dm D"]
    parts = {"R1": {"value": "1k", "lib": "Device:R"}, "R2": {"value": "1k", "lib": "Device:R"},
             "D1": {"value": "BAV99", "lib": "Diode:BAV99"}}
    pins = {"R1": {"1": "vcc", "2": "a"}, "R2": {"1": "vcc", "2": "c"}, "D1": {"1": "a", "2": "c", "3": "0"}}
    run, out = _run(monkeypatch, net, _Board(parts, pins, {"D1": {"if_avg": 0.2}}))
    v = out["checks"]["diode_forward"]
    assert v["status"] == "not checked" and "more than two terminals" in v["why"], v


def test_an_led_whose_ref_is_not_d_numbered_is_judged(monkeypatch):
    """LED1 is simulated as element DLED1; 10 Ω from 5 V drives it far past 20 mA."""
    net = ["VRAIL1 vcc 0 DC 5", "R1 vcc a 10", "DLED1 a 0 led", ".model led D(IS=1e-19 N=2 RS=5)"]
    parts = {"R1": {"value": "10", "lib": "Device:R"}, "LED1": {"value": "Red", "lib": "Device:LED"}}
    pins = {"R1": {"1": "vcc", "2": "a"}, "LED1": {"1": "0", "2": "a"}}
    run, out = _run(monkeypatch, net, _Board(parts, pins, {"LED1": {"if_max": 0.02}}))
    assert out["checks"]["diode_forward"]["status"] == "failed", out["checks"]
    assert [f["part"] for f in run.findings if f["check"] == "diode_forward"] == ["LED1"]


def test_when_the_currents_do_not_add_up_nothing_is_judged_on_them(monkeypatch):
    """R1 read at 150 Ω where 100 Ω ran: kcl fails, and diode_forward is not checked rather than passed."""
    ran = ["VRAIL1 vcc 0 DC 5", "R1 vcc a 100", "D1 a 0 led", "R9 a 0 1k", ".model led D(IS=1e-19 N=2 RS=5)"]
    read = [ln.replace("R1 vcc a 100", "R1 vcc a 150") for ln in ran]

    def fake_check(path, rails=None, then=None, **k):
        with tempfile.TemporaryDirectory() as d:
            vecs = SIM._run_worker([".title t"] + ran + [".end"], "op", Path(d), 60)["vectors"]
            then({"netlist": read, "vecs": vecs}, Path(d))
    monkeypatch.setattr(CV, "_check_voltages", fake_check)
    comp = frozenset(["vcc"])
    tree = NS(comp_of={"vcc": comp}, power={comp}, supply=lambda c: ["vcc"])
    monkeypatch.setattr(ST, "_Tree", lambda b, nominal=False: tree)
    monkeypatch.setattr(ST, "_power", lambda t: {"rails": {}})
    b = _led_board(if_max=1.0)
    b.parts["R9"], b.pins["R9"] = {"value": "1k", "lib": "Device:R"}, {"1": "a", "2": "0"}
    out = ST._Run(b)._dc_parts(tree)
    assert out["checks"]["kcl"]["status"] == "failed"
    assert out["checks"]["diode_forward"]["status"] == "not checked", out["checks"]
    assert out["currents"] == {}


def test_a_connector_that_only_taps_a_rail_is_not_judged_on_the_rails_budget(monkeypatch):
    """J2 sits on vcc, but power enters at J1: what J2 carries is not known, so it is not judged."""
    parts = {"J1": {"value": "Conn", "lib": "Connector:Conn_01x02"}, "J2": {"value": "Hdr", "lib": "Connector:Conn_01x02"},
             "R1": {"value": "10", "lib": "Device:R"}}
    pins = {"J1": {"1": "vin", "2": "GND"}, "J2": {"1": "vcc", "2": "GND"}, "R1": {"1": "vcc", "2": "GND"}}
    _run(monkeypatch, ["VRAIL1 vcc 0 DC 5", "R1 vcc 0 10"], _Board(parts, pins), rail_amps=0.5)  # stubs in place
    comp = frozenset(["vcc"])
    tree = NS(comp_of={"vcc": comp}, power={comp}, supply=lambda c: ["vin"])     # vcc's power enters at vin
    run = ST._Run(_Board(parts, pins, {"J2": {"i_pin": 0.01}}))
    out = run._dc_parts(tree)
    assert out["checks"]["connector_pin"]["status"] == "doesn't apply", out["checks"]
    assert not [f for f in run.findings if f["check"] == "connector_pin"]


def test_an_led_is_not_asked_for_a_power_rating(monkeypatch):
    """An LED's check is diode_forward; part_power has nothing else here, so it does not apply."""
    run, out = _run(monkeypatch, LED_CIRCUIT, _led_board(if_max=0.05))
    v = out["checks"]["part_power"]
    assert v["status"] == "doesn't apply" and "D1" not in v["why"], v


def test_a_capacitor_is_not_asked_for_a_power_rating(monkeypatch):
    """At DC a capacitor carries nothing: part_power must not list it as missing a p_max."""
    b = _led_board(if_max=0.05)
    b.parts["C1"], b.pins["C1"] = {"value": "100n", "lib": "Device:C"}, {"1": "a", "2": "0"}
    run, out = _run(monkeypatch, LED_CIRCUIT + ["C1 a 0 100n"], b)
    assert "C1" not in out["checks"]["part_power"]["why"], out["checks"]["part_power"]

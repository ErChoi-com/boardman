"""check_voltages on the gamepad board against a hand calculation, no ngspice: the whole chain (kicad-cli's
netlist, reading the drawn values, the rails, the generic LED model, ngspice, the currents) must give the
current the diode equation gives for the circuit as drawn.

The status LEDs: +3V3 (and the LED_STATUS pin, given as a 3.3 V rail) through 680 Ω into a green and a red
LED with no SPICE model, which check_voltages gives its generic LED (IS=1e-19, N=2, RS=5). Solving
    V = I·(R + RS) + N·Vt·ln(1 + I/IS)
by bisection gives the current; the anode sits at V − I·R. If the board's values change, this reference
must be rewritten by hand, which is the point: nothing here is read back from the code under test."""
from __future__ import annotations

import math
from pathlib import Path

import pytest

BOARD = Path(__file__).resolve().parents[1] / "examples" / "gamepad-two-stick" / "board" / "gamepad.kicad_sch"
VT = 1.380649e-23 * (27 + 273.15) / 1.602176634e-19     # ngspice's default TNOM, 27 °C
IS, N, RS = 1e-19, 2.0, 5.0                              # the generic LED check_voltages assumes
R_SERIES = 680.0                                         # R4 and R5 as drawn
RAIL = 3.3


def _led_current(v, r):
    lo, hi = 0.0, v / r
    for _ in range(200):
        i = (lo + hi) / 2
        if i * (r + RS) + N * VT * math.log1p(i / IS) > v:
            hi = i
        else:
            lo = i
    return (lo + hi) / 2


@pytest.fixture(scope="module")
def solved():
    from kicad_mcp.check_voltages import check_voltages
    return check_voltages(str(BOARD), rails={"+5V": 5.0, "VBUS": 5.0, "+3V3": RAIL, "LED_STATUS": RAIL})


def test_led_currents_match_the_diode_equation(solved):
    want = _led_current(RAIL, R_SERIES)
    assert 1.5e-3 < want < 2.5e-3, want                          # the hand calculation itself is sane
    got = solved["currents"]
    assert abs(got["R4"] - want) <= 1e-4 * want, (got["R4"], want)   # +3V3 -> D1 anode: pin 1 to pin 2
    assert abs(-got["R5"] - want) <= 1e-4 * want, (got["R5"], want)  # D2 anode -> LED_STATUS: drawn the other way


def test_led_anode_voltages_match(solved):
    want = RAIL - _led_current(RAIL, R_SERIES) * R_SERIES
    for net in ("Net-(D1-A)", "Net-(D2-A)"):
        assert abs(solved["nets"][net] - want) <= 1e-3, (net, solved["nets"][net], want)


def test_the_assumed_model_is_reported_not_hidden(solved):
    """The currents above rest on an assumed LED: check_voltages must say so for each LED."""
    assert set(solved["assumed_models"]) == {"D1", "D2"}, solved["assumed_models"]

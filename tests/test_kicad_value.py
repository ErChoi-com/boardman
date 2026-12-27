"""simulate.kicad_value reads a part's Value as KiCad draws it (SI notation), which is not SPICE's: on a
schematic '1M' is a megohm, in a SPICE netlist '1M' is a milliohm. Every check that judges a drawn Value
(resistor power, stress, worst case, co-simulation) reads it through this one function, so a wrong reading
here is a wrong voltage, current or power everywhere. Loaded on its own: no KiCad needed."""
from __future__ import annotations

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "simulate_alone", Path(__file__).resolve().parents[1] / "kicad_mcp" / "checks" / "simulate.py")
SIM = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(SIM)

DRAWN = {   # Value as drawn -> its value in base units
    "1M": 1e6, "2.2M": 2.2e6, "1MΩ": 1e6, "1Meg": 1e6, "1MEG": 1e6, "1meg": 1e6, "1M5": 1.5e6, "1M0": 1e6,
    "100m": 0.1, "100mΩ": 0.1, "10k": 1e4, "10K": 1e4, "10 k": 1e4, "10 kohm": 1e4, "4.7kΩ": 4.7e3,
    "4k7": 4.7e3, "0R1": 0.1, "4R7": 4.7, "R47": 0.47, "1R": 1.0, "0": 0.0, "47": 47.0,
    "2u2": 2.2e-6, "10uF": 1e-5, "100µ": 1e-4, "22μF": 2.2e-5, "100n 16V": 1e-7, "0.1uF/50V": 1e-7,
    "10k 1%": 1e4, "1,5k": 1.5e3, "2,2µF": 2.2e-6, "100 nF": 1e-7, "10µF": 1e-5, "10μF": 1e-5, "1kΩ": 1e3,
    "10k ±1%": 1e4, "4.7k/0.1W": 4.7e3, "1,000": 1e3, "0,500": 0.5, "1E3": 1e3, "1Megohm": 1e6, "1g": 1e9, "1e3": 1e3, "2.5e-3": 2.5e-3, "3.3V": 3.3,
}
NOT_A_NUMBER = ["R", "C", "DNP", "", "Conn_01x06", "MCP6002", "1.5k7", "10 7", "10kx", "1,5,6k", "k", "1/4W", "5%", "10k%", None]


def test_drawn_values_read_in_si_notation():
    for text, want in DRAWN.items():
        got = SIM.kicad_value(text)
        assert got is not None and abs(got - want) <= 1e-9 * max(1.0, abs(want)), (text, got, want)


def test_names_and_malformed_values_are_not_numbers():
    for text in NOT_A_NUMBER:
        assert SIM.kicad_value(text) is None, (text, SIM.kicad_value(text))


def test_spice_tokens_keep_spice_meaning():
    """The netlist reader is unchanged: there 'M' is milli and 'Meg' mega. The two readers disagree on exactly
    the drawn 'M' (the reason both exist)."""
    assert SIM._spice_value("1M") == 1e-3 and SIM._spice_value("1Meg") == 1e6
    assert SIM.kicad_value("1M") == 1e6
    for text in ("10k", "4k7", "100n", "2u2", "1Meg", "0R1"):
        assert abs(SIM._spice_value(text) - SIM.kicad_value(text)) <= 1e-12 * max(1, SIM.kicad_value(text)), text


def test_netlist_tokens_as_ngspice_reads_them():
    """What ngspice ran: a plain number with a SPICE scale; RKM is not something it reads as drawn."""
    for tok, want in (("4.7k", 4.7e3), ("1Meg", 1e6), ("1M", 1e-3), ("10k", 1e4), ("0.1", 0.1), ("1.5k", 1.5e3)):
        assert abs(SIM.ngspice_value(tok) - want) <= 1e-12 * max(1, want), tok
    for tok in ("4k7", "R47", "", "abc"):
        assert SIM.ngspice_value(tok) is None, tok

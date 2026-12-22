"""A diode across a motor (a flyback diode) is not a series link: the gamepad's D3, across M1, used to pass
link_current and link_heat at 0 A, though its real load is M1's current at turn-off. It is not checked,
with that reason, until that current is modelled."""
from pathlib import Path

BOARD = Path(__file__).resolve().parents[1] / "examples" / "gamepad-two-stick" / "board"


def test_the_motors_flyback_diode_is_not_checked_rather_than_passed_at_zero():
    from kicad_mcp.stress import check_stress
    r = check_stress(str(BOARD / "gamepad.kicad_sch"), str(BOARD / "intent.json"))
    assert not [f for f in r["findings"] if f["part"] == "D3"], [f for f in r["findings"] if f["part"] == "D3"]
    need = [n for n in r["needs"] if n["part"] == "D3"]
    assert [n["check"] for n in need] == ["flyback"] and "across M1" in need[0]["why"], need

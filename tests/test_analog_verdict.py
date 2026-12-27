"""check_analog with nothing asked of it is 'not checked', never passed (verdict.py)."""
import kicad_mcp  # noqa: F401
from kicad_mcp.checks import analog_check as A


def test_an_intent_with_no_analog_items_is_not_checked_not_passed():
    out = A.run("unused.kicad_sch", {"analog": {"tempco": {"R": "100ppm"}}})
    assert out["passed"] is None and out["status"] == "not checked" and "nothing to check" in out["why"], out
    assert not out["passed"]                     # None is falsy: no caller reads it as a pass

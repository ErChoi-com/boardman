"""How a check ends: passed, failed, or not checked with the reason.

A check that had nothing to look at (no schematic, no pins, no net named in the intent) used to
return the same thing as one that looked and found nothing wrong. Every check result that can end
that way is made here, so silence never reads as success: `passed` is True, False or None (not
checked), None is falsy, and a not-checked result always says why.
"""
from __future__ import annotations

PASSED, FAILED, NOT_CHECKED = "passed", "failed", "not checked"


def verdict(failed, not_checked: str | None = None) -> dict:
    """{status, passed} of one check, with `why` when some or all of it was not checked. A failure that
    was found counts even when the rest could not be checked, and the rest is still named."""
    if failed:
        return {"status": FAILED, "passed": False, **({"why": not_checked} if not_checked else {})}
    if not_checked:
        return {"status": NOT_CHECKED, "passed": None, "why": not_checked}
    return {"status": PASSED, "passed": True}


def unchecked(checks: dict[str, dict]) -> list[str]:
    """'name: why' of every check in {name: verdict} that was not checked, or not wholly."""
    return [f"{n}: {c['why']}" for n, c in checks.items() if c.get("why")]

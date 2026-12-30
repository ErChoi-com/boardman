"""How a check ends: passed, failed, partly or not checked with the reason, or "doesn't apply".

A check that had nothing to look at (no schematic, no pins, no net named in the intent) used to
return the same thing as one that looked and found nothing wrong. Every check result that can end
that way is made here, so silence never reads as success: `passed` is True, False or None (not
checked), None is falsy, and a not-checked result always says why.
"""
from __future__ import annotations

PASSED, FAILED, NOT_CHECKED = "passed", "failed", "not checked"
PARTLY = "partly checked"       # no fault found, and something was not looked at
NO_SUCH_THING = "doesn't apply"  # the design has none of the parts the check is about


def verdict(failed, not_checked: str | None = None, partly: bool = False) -> dict:
    """{status, passed} of one check, with `why` when some or all of it was not checked. A failure that
    was found counts even when the rest could not be checked, and the rest is still named. partly: the
    check was made, but for what not_checked says."""
    if failed:
        return {"status": FAILED, "passed": False, **({"why": not_checked} if not_checked else {})}
    if not_checked:
        return {"status": PARTLY if partly else NOT_CHECKED, "passed": None, "why": not_checked}
    return {"status": PASSED, "passed": True}


def not_there(looked_for: str) -> dict:
    """The verdict of a check about parts this design has none of. Only for a check that looked for the
    parts and their pins themselves: a missing net name or an empty result is 'not checked', as a part
    left unconnected has neither."""
    return {"status": NO_SUCH_THING, "passed": None, "why": f"doesn't apply: {looked_for}"}


def overall(checks: dict[str, dict]) -> dict:
    """One verdict for {name: verdict}. passed: every check passed or doesn't apply, and at least one
    passed. Anything short of that says in one sentence what was looked at and what was not."""
    of = {s: [n for n, c in checks.items() if c["status"] == s] for s in (PASSED, FAILED, NOT_CHECKED, PARTLY)}
    gaps = [f"{t}: {', '.join(of[s])}." for s, t in ((PARTLY, "Only partly checked"), (NOT_CHECKED, "Not checked")) if of[s]]
    if of[FAILED]:
        return verdict(True, " ".join([f"Failed: {', '.join(of[FAILED])}.", *gaps]))
    seen = of[PASSED] + of[PARTLY]
    if not seen:
        return verdict([], " ".join(gaps) or "Nothing to check.")
    return verdict([], " ".join([f"No problems found in {', '.join(seen)}.", *gaps]) if gaps else None, partly=True)


def unchecked(checks: dict[str, dict]) -> list[str]:
    """'name: why' of every check in {name: verdict} that was not checked, or not wholly."""
    return [f"{n}: {c['why']}" for n, c in checks.items() if c.get("why") and c["status"] != NO_SUCH_THING]

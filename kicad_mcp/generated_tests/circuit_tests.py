"""Export a board's checks as a small test file, for CI or for running without the MCP server.

The checks themselves live in check_board (design_check.py) and the rules in the project's
intent.json, so the file holds no recorded values: an intended edit passes as long as the board
still meets its intent, and nothing needs regenerating. One test per check_board section; the file
also runs on its own (python test_<board>_board.py, exit code 1 on a failure).
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from ..app import mcp

_REPO = Path(__file__).resolve().parent.parent
from ..checks.design_check import _SECTIONS  # one list: the export must follow check_board

_TEMPLATE = '''"""Board checks for {board}, written by kicad-mcp export_board_checks.

Runs check_board on the project: ERC, DC voltages, design maths, worst case over tolerances,
component stress, the drawing and the PCB, against the rules in intent.json. Change intent.json, not this file.
Run: python {fname}   (or pytest; one test per section). It exits 0 when nothing failed and some of it was checked,
and its last line then names what was not.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, {repo!r})  # kicad-mcp, if it is not installed
from kicad_mcp.checks.design_check import check_board  # noqa: E402

PROJECT = Path(__file__).resolve().parent / {rel!r}
SKIP = {skip}
_result = {{}}


def _check():
    if not _result:
        _result.update(check_board(str(PROJECT), skip=SKIP))
    return _result


def _section(name):
    s = _check()["sections"][name]
    if s["passed"] is None:   # a skip in the test report, not a pass
        raise unittest.SkipTest(s["why"])
    assert s["passed"], f"{{name}} failed:\\n  " + "\\n  ".join(s["failures"])

{tests}

def main():
    res = _check()
    for name, s in res["sections"].items():
        state = {{True: "PASS", False: "FAIL"}}.get(s["passed"], s["status"])
        print(f"{{state}} {{name}}" + (f": {{s['why']}}" if s["passed"] is None else "")
              + (f" ({{len(s['warnings'])}} warning(s))" if s["warnings"] else ""))
        for f in s["failures"]:
            print(f"     {{f}}")
    print(f"{{len(res['failures'])}} failure(s)" if res["passed"] is False else res.get("why") or res["status"])
    sys.exit(0 if res["status"] in ("passed", "partly checked") else 1)


if __name__ == "__main__":
    main()
'''


@mcp.tool()
def export_board_checks(path: str, out_path: str | None = None, intent: dict | None = None,
                        skip: list[str] | None = None) -> dict:
    """Write a small test file that runs check_board on this project (for CI, or to run without the
    MCP server): one test per section (erc, voltages, design, worst_case, stress, signals, drawing, pcb, copper). It records
    nothing; the rules come from the project's intent.json, so edits that keep the board within its
    intent still pass. intent: when given, written to <project>/intent.json first. path: project
    folder, .kicad_pro or .kicad_sch. out_path defaults to <project>/tests/test_<board>_board.py.
    Returns {path, tests, intent_path, passed_now, failures_now, not_checked_now, why_now (what was and wasn't checked, when not all was)}."""
    from ..checks.design_check import _project, check_board, load_intent
    skip = list(skip or [])
    if any(s not in _SECTIONS for s in skip):
        raise ValueError(f"skip: names must be from {list(_SECTIONS)}, got {skip!r}")
    sch, _ = _project(path)
    proj = sch.parent
    intent_path = proj / "intent.json"
    if intent is not None:
        load_intent(intent, str(sch))  # refuse a bad intent before writing anything
        intent_path.write_text(json.dumps(intent, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    board = re.sub(r"\W+", "_", sch.stem).strip("_") or "board"
    out = Path(out_path) if out_path else proj / "tests" / f"test_{board}_board.py"
    if out.suffix != ".py":
        raise ValueError("out_path must end in .py")
    out.parent.mkdir(parents=True, exist_ok=True)
    tests = "\n".join(f"\ndef test_{s}():\n    _section({s!r})\n" for s in _SECTIONS if s not in skip)
    text = _TEMPLATE.format(board=sch.name, fname=out.name, repo=str(_REPO),
                            rel=os.path.relpath(sch, out.parent).replace("\\", "/"), skip=repr(skip), tests=tests)
    out.write_text(text, encoding="utf-8")
    res = check_board(str(sch), skip=skip)
    return {"path": str(out), "tests": re.findall(r"^def (test_\w+)", text, re.M),
            "intent_path": str(intent_path) if intent_path.exists() else None,
            "passed_now": res["passed"], "failures_now": list(res["failures"]), "not_checked_now": list(res["not_checked"]),
            **({"why_now": res["why"]} if res.get("why") else {})}

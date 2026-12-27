"""The README's example does what the README shows.

Runs examples/gamepad-two-stick/play.py as a reader does and holds its lines against the block in the README: the same
words, and each number within 3 % or half a millisecond slice (ngspice's version moves them a little).

Needs Renode (RENODE), libngspice, kicad-cli (KICAD_BIN) and arm-none-eabi-gcc.
"""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from xml.dom import minidom

ROOT = Path(__file__).resolve().parents[1]
NUMBER = re.compile(r"\d+(?:\.\d+)?")


def _differs(shown: str, printed: str) -> str | None:
    """Why two texts don't tell the same run, or None."""
    a, b = (" ".join(NUMBER.sub("#", t).split()) for t in (shown, printed))
    if a != b:
        return f"other words:\n{shown}\nagainst\n{printed}"
    for x, y in zip(NUMBER.findall(shown), NUMBER.findall(printed)):
        if abs(float(x) - float(y)) > max(0.5, 0.03 * abs(float(x))):
            return f"{x} in the README, {y} printed"


def test_the_readmes_example_prints_what_the_readme_shows(work):
    """Catches: a README whose figures no longer come out, a button reported twice for one press, a picture that is no SVG."""
    shutil.copytree(ROOT / "examples" / "gamepad-two-stick", work / "g", ignore=shutil.ignore_patterns("out"))
    r = subprocess.run([sys.executable, str(work / "g" / "play.py"), str(work / "run.svg")], capture_output=True, encoding="utf-8",
                       timeout=600, env={**os.environ, "PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8"})
    assert r.returncode == 0, r.stdout + r.stderr
    shown = re.search(r"/play\.py\n```.*?```text\n(.*?)```", (ROOT / "README.md").read_text(encoding="utf-8"), re.S).group(1)
    printed = "".join(ln for ln in r.stdout.splitlines(True) if re.match(r" *\d+\.\d ms", ln))
    assert not (why := _differs(shown, printed)), why
    assert minidom.parse(str(work / "run.svg")).documentElement.tagName == "svg"
    # the comparison itself sees a wrong number, a missing line and another button
    assert _differs(shown, shown.replace("255 (30%)", "255 (50%)")) and _differs(shown, shown.replace("buttons: A", "buttons: B"))
    assert _differs(shown, "\n".join(shown.splitlines()[1:]))

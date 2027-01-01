"""The README's example does what the README shows.

Runs examples/gamepad-two-stick/play.py as a reader does and holds its lines against the block in the README: the same
words, and the numbers as close as ngspice's versions are to each other. The picture on the page is held against a new one the same way.

Needs Renode (RENODE), libngspice and kicad-cli (KICAD_BIN); the comparison with a new build arm-none-eabi-gcc and sh.
"""
import re
import shutil
import subprocess
import sys
from pathlib import Path

from kicad_mcp.sim.fwsim import elf_image

ROOT = Path(__file__).resolve().parents[1]
NUMBER = re.compile(r"\d+(?:\.\d+)?")
OFF = {2: 0.05, 1: 0.6, 0: 1.0}         # by decimals: volts, milliseconds (one slice is 0.5), counts and percent; from 200 on (the motor's mA) 3 %
PIXELS = 4.0                            # of a strip 70 high


def _differs(shown: str, printed: str, off=OFF) -> str | None:
    """Why two texts don't tell the same run, or None."""
    a, b = (" ".join(NUMBER.sub("#", t).split()) for t in (shown, printed))
    if a != b:
        return f"other words:\n{shown[:900]}\nagainst\n{printed[:900]}"
    for x, y in zip(NUMBER.findall(shown), NUMBER.findall(printed)):
        most = off if isinstance(off, float) else max(off[len(x.partition(".")[2])], 0.03 * float(x) if float(x) >= 200 else 0)
        if abs(float(x) - float(y)) > most:
            return f"{x} in the README, {y} now"


def test_the_firmware_that_is_played_is_the_one_in_the_folder(work):
    """Catches a change to the sources without a new gamepad.elf beside them."""
    kept = ROOT / "examples" / "gamepad-two-stick" / "firmware"
    shutil.copytree(kept, work / "f", ignore=shutil.ignore_patterns("out"))
    subprocess.run([shutil.which("sh"), str(work / "f" / "build.sh")], check=True, capture_output=True, timeout=120)
    assert elf_image(str(work / "f" / "out" / "gamepad.elf")) == elf_image(str(kept / "gamepad.elf")), "copy firmware/out/gamepad.elf over firmware/gamepad.elf"


def test_the_readmes_example_prints_what_the_readme_shows(work):
    """Catches: a README whose figures no longer come out, a button reported twice for one press, a picture on
    the page that play.py no longer draws."""
    shutil.copytree(ROOT / "examples" / "gamepad-two-stick", work / "g", ignore=shutil.ignore_patterns("out"))
    # started this way because KiCad's Python on Windows takes no PYTHONPATH, and the copy has no kicad_mcp two folders up
    start = f"import runpy, sys; sys.path.insert(0, {str(ROOT)!r}); sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')"
    r = subprocess.run([sys.executable, "-c", start, str(work / "g" / "play.py"), str(work / "run.svg")], capture_output=True, encoding="utf-8",
                       timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    shown = re.search(r"/play\.py\n```.*?```text\n(.*?)```", (ROOT / "README.md").read_text(encoding="utf-8"), re.S).group(1)
    printed = "".join(ln for ln in r.stdout.splitlines(True) if re.match(r" *\d+\.\d ms", ln))
    assert not (why := _differs(shown, printed)), why
    page, now = ((p.read_text(encoding="utf-8")) for p in (ROOT / "docs" / "images" / "gamepad-run.svg", work / "run.svg"))
    assert not (why := _differs(page, now, PIXELS)), why
    words = [" ".join(re.findall(r">([^<>]+)</text>", s)) for s in (page, now)]
    assert not (why := _differs(*words)), why
    # the comparison itself sees a wrong count, a wrong voltage, another button and a missing line
    for good, bad in (("X = 77", "X = 80"), ("to 4.71 V", "to 4.80 V"), ("A pressed", "B pressed"), (shown.splitlines(True)[0], "")):
        assert good in shown and _differs(shown, shown.replace(good, bad)), (good, bad)

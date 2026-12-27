"""Why ATmega / ATtiny firmware runs on avr8js and not on simavr: the same program on both, against the datasheet's
formulas for a fast PWM, a phase-correct PWM and the ADC's 13 clocks.

simavr is GPL: this only runs its own `run_avr` program (on PATH, or named by RUN_AVR). Needs avr-gcc too.
    python benchmarks/avr_sims.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from kicad_mcp.sim import fwsim  # noqa: E402

PINS = {"PD6": "D6", "PD5": "D5", "PB3": "B3"}
EXPECTED = {"PD6": (16e6 / 64 / 256, 64 / 256), "PD5": (0, 1), "PB3": (16e6 / 64 / 510, 128 / 255), "adc": 13 * 128}
END = 0.05          # both run at least this long; pins are measured over whole periods


def wave(edges: list[tuple[float, int]]) -> tuple[float, float]:
    """(Hz, duty) between the first and last rising edge; (0, level) of a pin that stays put."""
    changes = [e for i, e in enumerate(edges) if i == 0 or e[1] != edges[i - 1][1]]
    ups = [t for t, v in changes if v]
    if len(ups) < 3:
        return 0, changes[-1][1] if changes else 0
    high = sum(b[0] - a[0] for a, b in zip(changes, changes[1:]) if a[1] and ups[0] <= a[0] < ups[-1])
    return (len(ups) - 1) / (ups[-1] - ups[0]), high / (ups[-1] - ups[0])


def on_simavr(elf: Path) -> dict:
    vcd = elf.with_suffix(".vcd")
    r = subprocess.run([os.environ.get("RUN_AVR", "run_avr"), "-m", "atmega328p", "-f", "16000000", "-o", str(vcd),
                        *[x for n in PINS.values() for x in ("-at", f"{n}=portpin@{n}")], str(elf)],
                       capture_output=True, text=True, timeout=60)
    t, edges, names = 0.0, {p: [] for p in PINS}, dict(zip("!\"#", PINS))
    for line in vcd.read_text().split("$enddefinitions $end")[1].splitlines():
        if line[:1] == "#":
            t = int(line[1:]) * 1e-9
        elif line[:1] in "01" and line[1:] in names:
            edges[names[line[1:]]].append((t, int(line[0])))
    return {**{p: wave(e) for p, e in edges.items()}, "adc": int(re.search(r"in (\d+)", r.stdout + r.stderr)[1])}


def on_avr8js(elf: Path) -> dict:
    w = fwsim.Worker("atmega328p", str(elf), osc_hz=16e6, ckdiv8=False, avcc=5.0, aref=None, pulls={}, pins=list(PINS))
    try:
        s = w.run(END + 0.01)
        text = bytes(s["uart"]["usart0"]).decode()
        return {**{p: (s["pins"][p]["hz"], s["pins"][p]["duty"]) if "hz" in s["pins"][p] else (0, s["pins"][p]["level"])
                   for p in PINS}, "adc": int(re.search(r"in (\d+)", text)[1])}
    finally:
        w.close()


def main() -> int:
    if not shutil.which(os.environ.get("RUN_AVR", "run_avr")):
        print("simavr's run_avr isn't on PATH and RUN_AVR doesn't name it", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory() as d:
        elf = Path(d) / "avr_sims.elf"
        subprocess.run(["avr-gcc", "-mmcu=atmega328p", "-DF_CPU=16000000UL", "-Os", str(HERE / "avr_sims.c"), "-o", str(elf)],
                       check=True)
        got = {"datasheet": EXPECTED, "avr8js": on_avr8js(elf), "simavr": on_simavr(elf)}
    print(f"{'':10} {'PD6 fast PWM':>18} {'PD5 OCR = top':>18} {'PB3 phase-correct':>18} {'ADC cycles':>11}")
    for name, g in got.items():
        print(f"{name:10} " + " ".join(f"{g[p][0]:9.1f} Hz {g[p][1]:.3f}".rjust(18) for p in PINS) + f" {g['adc']:11}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""The figures to measure on the finished board, from the same circuit simulation the property tests use.

    python examples/gamepad-two-stick/predict.py        (KiCad 10 and ngspice installed, see the main README)

Change CASES to the supply and cable really used, run it again, and compare those figures with the scope's.
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from kicad_mcp.checks.design_check import load_intent  # noqa: E402
from kicad_mcp.generated_tests import circuit_props as C  # noqa: E402

SCH = str(HERE / "board" / "gamepad.kicad_sch")
#        what                                         volts  cable H  cable ohm
CASES = [("bench: 5.0 V, 1 m cable", 5.0, 0.7e-6, 0.2),
         ("bench: 5.0 V, 2 m cable", 5.0, 1.5e-6, 0.3),
         ("worst: 5.5 V, 2 m thick cable", 5.5, 1.5e-6, 0.1)]


def board(r8=True, c11=True):
    b = C.Board(SCH, load_intent(None, SCH))
    if not r8:
        b.models["R8"]["value"] = 1e-3      # a wire in its place
    if not c11:
        del b.models["C11"]
    return b


def case(volts, henry, ohm, load):
    return ("vbus", volts), ("cable_l", henry), ("cable_r", ohm), ("load", load)


def spikes():
    """[(R8 fitted, C11 fitted, what, peak of +5V in V, when in us, peak of VBUS in V, charge in uC)]"""
    rows = []
    for r8, c11 in ((True, True), (True, False), (False, True), (False, False)):
        b = board(r8, c11)
        seen = {}
        keep = C.simulate
        C.simulate = lambda *a, **k: seen.setdefault("vec", keep(*a, **k))       # the waveform as well as its peak
        try:
            res = C.hot(b, [case(v, h, o, 0.1) for _, v, h, o in CASES])
        finally:
            C.simulate = keep
        for i, (row, (what, *_)) in enumerate(zip(res, CASES)):
            wave = list(C._v(seen["vec"], "+5V", i))
            at = seen["vec"]["time"][wave.index(max(wave))] * 1e6
            rows.append((r8, c11, what, row["peak"]["+5V"], at, row["peak"]["VBUS"], row["charge"] * 1e6))
    return rows


def steady():
    """[(mA, fuse in ohm, {net: V})] at 5.0 V through a 1 m cable; the intent's full load is 160 mA. The fuse is 0.15 ohm at
    its lowest and may be 0.70 after it has once tripped."""
    out = []
    for ohm in (0.15, 0.70):
        b = board()
        b.models["F1"]["value"] = ohm
        out += [(ma, ohm, v) for ma, v in zip((27, 160), C.dc(b, [case(5.0, 0.7e-6, 0.2, ma / 160) for ma in (27, 160)]))]
    return out


if __name__ == "__main__":
    print("R8    C11   case                           +5V peak   at       VBUS peak  charge")
    for r8, c11, what, peak, at, vbus, q in spikes():
        print(f"{'0.47' if r8 else 'wire':5} {'yes' if c11 else 'no':5} {what:30} {peak:5.2f} V  {at:5.1f} us  {vbus:5.2f} V    {q:4.1f} uC")
    for ma, ohm, v in steady():
        print(f"{ma} mA, fuse {ohm:.2f} ohm: " + ", ".join(f"{n} {v[n]:.3f} V" for n in ("VBUS", "+5V", "+3V3")))

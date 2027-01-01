"""The gamepad's circuit in ngspice, one question at a time.    python circuit.py

Part values are read from ../design/pocket.net, so a change there shows here. What a part's own datasheet doesn't say is marked "assumed".
Nothing here was measured on a real board."""
import math
import os
import re
import sys
import tempfile
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../.."))
from kicad_mcp.checks.simulate import _run_worker  # noqa: E402  (boardman's own way to ngspice, which needs its library only)

NET = open(os.path.join(HERE, "../design/pocket.net"), encoding="utf-8").read()


def value(ref):
    """R7 -> 1e6, C14 -> 10e-9, from the netlist's own line."""
    kind, number = re.match(r"([A-Z]+)(\d+)", ref).groups()
    for m in re.finditer(rf"^{kind}(\d+)(?:-{kind}(\d+))? \S+ \"?([\d.]+)([pnukMm]?)", NET, re.M):
        if int(m[1]) <= int(number) <= int(m[2] or m[1]):
            return float(m[3]) * {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "M": 1e6, "": 1}[m[4]]
    raise KeyError(ref)


class Run:
    """One run of ngspice: ask it for what a node or a source's current did, in seconds, volts and amperes."""
    def __init__(self, body, tran):
        with tempfile.TemporaryDirectory() as d:
            got = _run_worker(["gamepad", *body.strip().splitlines(), ".options method=gear reltol=1e-4", ".end"], "tran " + tran, Path(d), 60)
        self.v = {k.lower(): x["re"] for k, x in got["vectors"].items()}

    def part(self, name, since=0.0):
        return [(t, x) for t, x in zip(self.v["time"], self.v[name]) if t >= since]

    def high(self, name, since=0.0):
        return max(x for _, x in self.part(name, since))

    def low(self, name, since=0.0):
        return min(x for _, x in self.part(name, since))

    def last(self, name):
        return self.v[name][-1]

    def mean(self, name, since):
        p = self.part(name, since)
        return sum((b[0] - a[0]) * (a[1] + b[1]) / 2 for a, b in zip(p, p[1:])) / (p[-1][0] - p[0][0])

    def reaches(self, name, level):
        """When it first rises through a level."""
        p = self.part(name)
        return next(a[0] + (b[0] - a[0]) * (level - a[1]) / (b[1] - a[1]) for a, b in zip(p, p[1:]) if a[1] < level <= b[1])


def stick():
    """A 10 k track, the finger at its middle: 2.5 k feeds the capacitor. Jump of most of the range; when is the rest under one step of 4096?"""
    r = Run(f"V1 a 0 PWL(0 0.4 1u 0.4 2u 1.4)\nR1 a b 2.5k\nC1 b 0 {value('C14')}", "0.1u 1m 0 0.1u")
    return [("Stick filter: time until the last step of 4096 is right", r.reaches("b", 1.39956) * 1e6 - 2, "µs", 0, 250)]


def trigger():
    r = Run(f"V1 a 0 PWL(0 0.4 1u 0.4 2u 1.4)\nR1 a b {value('R13')}\nC1 b 0 {value('C22')}", "0.1u 1m 0 0.1u")
    return [("Trigger filter: the same", r.reaches("b", 1.39956) * 1e6 - 2, "µs", 0, 250)]


def battery_reading():
    r7, r8, c = value("R7"), value("R8"), value("C5")
    return [("Battery reading at 4.2 V", 4.2 * r8 / (r7 + r8), "V", 2.0, 2.4), ("Its time to settle to 1 %", 4.6 * c * r7 * r8 / (r7 + r8) * 1e3, "ms", 0, 500),
            ("What the divider costs, always", 4.2 / (r7 + r8) * 1e6, "µA", 0, 5)]


MOTOR = "R{0} {1} m{0} 30\nL{0} m{0} n{0} 0.3m\nE{0} n{0} {2} VALUE={{{3}}}\n"       # a coin motor: 30 ohm and 0.3 mH assumed (sold as 3 V, 70 mA running)
FET = ".model fet nmos level=1 vto=1.0 kp=20 rd=0.02 rs=0.01 cbd=60p cgso=300n cgdo=80n\n"   # AO3400A: about 40 mohm at 3.3 V
DIODE = ".model sk d is=3u rs=0.15 n=1.05 cjo=60p bv=40\n"                                # 1N5819WS


def rumble():
    """One motor at the cell's fullest, 20 kHz, the share that gives 3 V on average; then a standing start at full power."""
    share, gate = 3.0 / 4.2, f"Rg g 0 {value('R15')}\n"
    run = Run(FET + DIODE + f"V1 s 0 4.2\n{MOTOR.format(1, 's', 'd', '0.9')}D1 d s sk\nM1 d g 0 0 fet w=1 l=1\n{gate}V2 g 0 PULSE(0 3.3 0 50n 50n {share * 50e-6} 50u)", "50n 3m 0 50n")
    start = Run(FET + DIODE + f"V1 s 0 4.2\n{MOTOR.format(1, 's', 'd', '0')}D1 d s sk\nM1 d g 0 0 fet w=1 l=1\n{gate}V2 g 0 PWL(0 0 1u 3.3)", "1u 2m")
    return [("Rumble motor, steady", run.mean("l1#branch", 2e-3) * 1e3, "mA", 40, 100), ("Rumble motor held still at full power", start.high("l1#branch") * 1e3, "mA", 80, 200),
            ("The switch's voltage while it does that", start.last("d") * 1e3, "mV", 0, 30), ("Highest voltage at the switch (it takes 30 V)", run.high("d", 2e-3), "V", 0, 10)]


def rail():
    """Both motors start at once on a nearly empty cell: does the 3.3 V supply hold? Cell 0.15 ohm + plug and tracks 0.1 (assumed), the
    reverse-polarity switch 0.06, the charger's switch 0.05 to 0.1 ohm; the regulator drops 0.25 V at 100 mA, so about 2.5 ohm when it runs out of room."""
    load = "".join(MOTOR.format(i, "s", f"d{i}", "0") + f"D{i} d{i} s sk\nM{i} d{i} g 0 0 fet w=1 l=1\n" for i in (1, 2))
    r = Run(FET + DIODE + f"V1 c 0 3.4\nR9 c s 0.41\nC1 s 0 {value('C3') + value('C4')}\n{load}V2 g 0 PWL(0 0 1m 0 1.001m 3.3)\nB1 r 0 V=min(3.3, v(s))\nR8 r o 2.5\nC2 o 0 {value('C7')}\nI1 o 0 15m", "2u 5m 0 2u")
    return [("Lowest motor supply, both motors starting, cell at 3.4 V", r.low("s", 0.5e-3), "V", 3.1, 3.5), ("Lowest 3.3 V supply then (the radio chip runs down to 1.7 V)", r.low("o", 0.5e-3), "V", 2.8, 3.35)]


def sensors():
    """The 1.8 V switched on: its chip limits at about 0.5 A (assumed), the capacitors there fill."""
    c = value("C9") + value("C18") + value("C19") + value("C20") + value("C21")
    return [("Sensor supply: time to rise", c * 1.8 / 0.5 * 1e6, "µs", 0, 300)]


def plug_in():
    """A charged 1 m cable pushed in: 1 uH and 0.1 ohm (assumed). What the charger and the radio module's USB pin see, with the clamp D1."""
    clamp = ".model z d is=1n rs=0.13 bv=7.98 ibv=1m cjo=300p\n"
    r = Run(clamp + f"V1 a 0 PWL(0 0 10n 5.25)\nL1 a b 1u\nR1 b in 0.1\nC1 in 0 {value('C1')} IC=0\nD1 0 in z\nR2 in u {value('R18')}\nC2 u 0 {value('C24')} IC=0\nR3 in 0 1k", "10n 400u 0 10n uic")
    return [("Plugging in: highest at the charger (it takes 28 V)", r.high("in"), "V", 5, 12), ("Plugging in: highest at the radio module's USB pin (it takes 5.8 V)", r.high("u"), "V", 5, 5.8)]


def charger():
    """The BQ24075's own formulas and limits, from its datasheet (SLUS810)."""
    hot, cold = (1 / (1 / 298.15 + math.log(v / 75e-6 / 10e3) / 3380) - 273.15 for v in (0.300, 2.100))
    return [("Charging current", 890 / value("R3") * 1e3, "mA", 100, 250), ("Most it takes from USB (set by its EN pins)", 500.0, "mA", 400, 500),
            ("Charging stops above", hot, "°C", 45, 55), ("Charging stops below", cold, "°C", -2, 5)]


def backwards():
    """The cell plugged in the wrong way round, without and with the cable. The charger feeds 11 mA at most into a pin it takes for a
    shorted cell (below 1.8 V), so its switch to the cell can't open far. Q1: AO3401A, typical threshold 0.9 V."""
    body = ".model pf pmos level=1 vto=-0.9 kp=15 rd=0.02 rs=0.01\n.model bd d is=1n rs=0.05\nV1 c 0 -4.2\nM1 c 0 v v pf w=1 l=1\nD1 c v bd\n" + f"C1 v 0 {value('C2')} IC=0\nR1 v 0 2meg\n"
    off = Run(body, "1u 20m uic")
    on = Run(body + "B1 0 v I=min(0.011, max(0, (5-v(v))*1))\n", "1u 20m uic")
    return [("Cell in backwards, no cable: current through it", abs(off.last("v1#branch")) * 1e6, "µA", 0, 10), ("The same with the cable in", abs(on.last("v1#branch")) * 1e3, "mA", 0, 12),
            ("Voltage on the board's side then", on.last("v"), "V", 0, 1.8)]


def lights():
    return [("Status light", (3.2 - 2.0) / value("R10") * 1e3, "mA", 0.5, 5), ("Charging light", (4.9 - 2.0 - 0.2) / value("R6") * 1e3, "mA", 1, 5)]


if __name__ == "__main__":
    bad = 0
    print("| What | Result | Wanted |\n|---|---|---|")
    for part in (stick, trigger, battery_reading, sensors, rail, rumble, charger, plug_in, backwards, lights):
        for what, got, unit, low, high in part():
            ok = low <= got <= high
            bad += not ok
            print(f"| {what} | {got:.3g} {unit} | {low} to {high}{'' if ok else '  <-- outside'} |")
    raise SystemExit(bad)

"""The gamepad's circuit in ngspice, one question at a time.    python circuit.py

Part values are read from ../design/pocket.net, so a change there shows here. What a part's own datasheet doesn't say is marked "assumed".
Nothing here was measured on a real board."""
import math
import os
import re
import subprocess
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
NET = open(os.path.join(HERE, "../design/pocket.net"), encoding="utf-8").read()


def value(ref):
    """R7 -> 1e6, C14 -> 10e-9, from the netlist's own line."""
    kind, number = re.match(r"([A-Z]+)(\d+)", ref).groups()
    for m in re.finditer(rf"^{kind}(\d+)(?:-{kind}(\d+))? \S+ \"?([\d.]+)([pnukMm]?)", NET, re.M):
        if int(m[1]) <= int(number) <= int(m[2] or m[1]):
            return float(m[3]) * {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "M": 1e6, "": 1}[m[4]]
    raise KeyError(ref)


def spice(body, tran, *measures):
    """Run one circuit; each measure is 'name ... ' as ngspice's .meas takes it. Gives {name: value}."""
    text = "gamepad\n" + body + f"\n.options method=gear reltol=1e-4\n.tran {tran}\n" + "\n".join(".meas tran " + m for m in measures) + "\n.end\n"
    with tempfile.TemporaryDirectory() as d:
        open(os.path.join(d, "a.cir"), "w").write(text)
        out = subprocess.run(["ngspice", "-b", "a.cir"], cwd=d, capture_output=True, text=True).stdout
    got = {m[1]: float(m[2]) for m in re.finditer(r"^(\w+)\s+=\s+([-+\d.eE]+)", out, re.M)}
    lost = [m.split()[0] for m in measures if m.split()[0].lower() not in got]
    if lost:
        raise RuntimeError(f"no result for {lost}:\n{out[-1500:]}")
    return got


def stick():
    """A 10 k track, the finger at its middle: 2.5 k feeds the capacitor. Jump of most of the range; when is the rest under one step of 4096?"""
    r = spice(f"V1 a 0 PWL(0 0.4 1u 0.4 2u 1.4)\nR1 a b 2.5k\nC1 b 0 {value('C14')}", "0.1u 1m 0 0.1u", "t WHEN v(b)=1.39956 RISE=1")
    return [("Stick filter: time until the last step of 4096 is right", r["t"] * 1e6 - 2, "µs", 0, 250)]


def trigger():
    r = spice(f"V1 a 0 PWL(0 0.4 1u 0.4 2u 1.4)\nR1 a b {value('R13')}\nC1 b 0 {value('C22')}", "0.1u 1m 0 0.1u", "t WHEN v(b)=1.39956 RISE=1")
    return [("Trigger filter: the same", r["t"] * 1e6 - 2, "µs", 0, 250)]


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
    run = spice(FET + DIODE + f"V1 s 0 4.2\n{MOTOR.format(1, 's', 'd', '0.9')}D1 d s sk\nM1 d g 0 0 fet w=1 l=1\n{gate}V2 g 0 PULSE(0 3.3 0 50n 50n {share * 50e-6} 50u)",
                "50n 3m 2m 50n", "i AVG v(s) FROM=2m TO=3m", "m AVG i(L1) FROM=2m TO=3m", "peak MAX v(d) FROM=2m TO=3m")
    start = spice(FET + DIODE + f"V1 s 0 4.2\n{MOTOR.format(1, 's', 'd', '0')}D1 d s sk\nM1 d g 0 0 fet w=1 l=1\n{gate}V2 g 0 PWL(0 0 1u 3.3)", "1u 2m", "m MAX i(L1)", "on FIND v(d) AT=1.9m")
    return [("Rumble motor, steady", run["m"] * 1e3, "mA", 40, 100), ("Rumble motor held still at full power", start["m"] * 1e3, "mA", 80, 200),
            ("The switch's voltage while it does that", start["on"] * 1e3, "mV", 0, 30), ("Highest voltage at the switch (it takes 30 V)", run["peak"], "V", 0, 10)]


def rail():
    """Both motors start at once on a nearly empty cell: does the 3.3 V supply hold? Cell 0.15 ohm + plug and tracks 0.1 (assumed), the
    reverse-polarity switch 0.06, the charger's switch 0.05 to 0.1 ohm; the regulator drops 0.25 V at 100 mA, so about 2.5 ohm when it runs out of room."""
    load = "".join(MOTOR.format(i, "s", f"d{i}", "0") + f"D{i} d{i} s sk\nM{i} d{i} g 0 0 fet w=1 l=1\n" for i in (1, 2))
    r = spice(FET + DIODE + f"V1 c 0 3.4\nR9 c s 0.41\nC1 s 0 {value('C3') + value('C4')}\n{load}V2 g 0 PWL(0 0 1m 0 1.001m 3.3)\nB1 r 0 V=min(3.3, v(s))\nR8 r o 2.5\nC2 o 0 {value('C7')}\nI1 o 0 15m",
              "2u 5m 0 2u", "s MIN v(s) FROM=0.5m TO=5m", "o MIN v(o) FROM=0.5m TO=5m")
    return [("Lowest motor supply, both motors starting, cell at 3.4 V", r["s"], "V", 3.1, 3.5), ("Lowest 3.3 V supply then (the radio chip runs down to 1.7 V)", r["o"], "V", 2.8, 3.35)]


def sensors():
    """The 1.8 V switched on: its chip limits at about 0.5 A (assumed), the capacitors there fill."""
    c = value("C9") + value("C18") + value("C19") + value("C20") + value("C21")
    return [("Sensor supply: time to rise", c * 1.8 / 0.5 * 1e6, "µs", 0, 300)]


def plug_in():
    """A charged 1 m cable pushed in: 1 uH and 0.1 ohm (assumed). What the charger and the radio module's USB pin see, with the clamp D1."""
    clamp = ".model z d is=1n rs=0.13 bv=7.98 ibv=1m cjo=300p\n"
    r = spice(clamp + f"V1 a 0 PWL(0 0 10n 5.25)\nL1 a b 1u\nR1 b in 0.1\nC1 in 0 {value('C1')} IC=0\nD1 0 in z\nR2 in u {value('R18')}\nC2 u 0 {value('C24')} IC=0\nR3 in 0 1k",
              "10n 400u 0 10n UIC", "c MAX v(in)", "u MAX v(u)")
    return [("Plugging in: highest at the charger (it takes 28 V)", r["c"], "V", 5, 12), ("Plugging in: highest at the radio module's USB pin (it takes 5.8 V)", r["u"], "V", 5, 5.8)]


def charger():
    """The BQ24075's own formulas and limits, from its datasheet (SLUS810)."""
    hot, cold = (1 / (1 / 298.15 + math.log(v / 75e-6 / 10e3) / 3380) - 273.15 for v in (0.300, 2.100))
    return [("Charging current", 890 / value("R3") * 1e3, "mA", 100, 250), ("Most it takes from USB (set by its EN pins)", 500.0, "mA", 400, 500),
            ("Charging stops above", hot, "°C", 45, 55), ("Charging stops below", cold, "°C", -2, 5)]


def backwards():
    """The cell plugged in the wrong way round, without and with the cable. The charger feeds 11 mA at most into a pin it takes for a
    shorted cell (below 1.8 V), so its switch to the cell can't open far. Q1: AO3401A, typical threshold 0.9 V."""
    body = ".model pf pmos level=1 vto=-0.9 kp=15 rd=0.02 rs=0.01\n.model bd d is=1n rs=0.05\nV1 c 0 -4.2\nM1 c 0 v v pf w=1 l=1\nD1 c v bd\n" + f"C1 v 0 {value('C2')} IC=0\nR1 v 0 2meg\n"
    off = spice(body, "1u 20m UIC", "i FIND i(V1) AT=19m", "v FIND v(v) AT=19m")
    on = spice(body + "B1 0 v I=min(0.011, max(0, (5-v(v))*1))\n", "1u 20m UIC", "i FIND i(V1) AT=19m", "v FIND v(v) AT=19m")
    return [("Cell in backwards, no cable: current through it", abs(off["i"]) * 1e6, "µA", 0, 10), ("The same with the cable in", abs(on["i"]) * 1e3, "mA", 0, 12),
            ("Voltage on the board's side then", on["v"], "V", 0, 1.8)]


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

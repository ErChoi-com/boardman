"""run.py [SCHEMATIC]: draws the simulation circuits (*.net), runs everything through boardman's own tools and prints a table.

The assumptions stand in the circuits and in results.md."""
import json
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).parent
BOARDMAN = HERE.parents[2]
os.environ.setdefault("KICAD_MCP_ANSWER_CHARS", "0")
sys.path[:0] = [str(BOARDMAN), str(BOARDMAN / "tests"), str(HERE.parent / "design")]
from tools import t                                     # noqa: E402  boardman's tools, as a client calls them
from kicad_mcp.design.netlist_design import parse       # noqa: E402
from plain_answer import plain                          # noqa: E402  an answer's tables as plain rows
from kicad_mcp.checks.simulate import kicad_value       # noqa: E402
import netlist                                          # noqa: E402

SCH = sys.argv[1] if len(sys.argv) > 1 else str(HERE.parent / "board" / "fpga_computer.kicad_sch")
rows = []


def ask(tool, **args):
    said = t(tool, **args)
    if said.startswith("ERROR"):
        sys.exit(f"{tool}: {said}")
    return plain(json.loads(said))


def draw(name, source=None, **values):
    text = (HERE / f"{source or name}.net").read_text()
    for k, v in values.items():
        text = text.replace("{%s}" % k, str(v))
    shutil.rmtree(HERE / name, ignore_errors=True)      # design_from_netlist wants an empty directory
    ask("design_from_netlist", directory=str(HERE / name), name=name, netlist=text, pcb=False)
    return str(HERE / name / f"{name}.kicad_sch")


def runs(sch, analysis, params, measure, vary):
    """Every run's figures: [{part: value, figure: value}]"""
    return ask("simulate", schematic_path=sch, analysis=analysis, params=params, measure=measure, vary={"parts": vary})["each"]


def row(what, value, unit, limit=None, least=False, source=""):
    ok = "" if limit is None else "ok" if (value >= limit if least else value <= limit) else "FAILS"
    rows.append((what, f"{value:.4g} {unit}", "" if limit is None else f"{'>=' if least else '<='} {limit:g}", ok, source))


# ---- what hangs on each rail, from the board's netlist
design = parse(netlist.netlist(json.loads((HERE.parent / "design" / "pins.json").read_text())))
farad = {net: 1e6 * sum(kicad_value(design["parts"][q.split(".")[0]][1], "C") for q in pins if q[0] == "C" and q[1].isdigit())
         for net, pins in design["nets"].items() if net in ("+5V", "+3V3", "+1V2")}
for net in ("+3V3", "+1V2"):
    row(f"{net}: capacitors on the rail, nominal", farad[net], "uF", 52.8, source="TLV62569 table 4: 2 x 22 uF + 20 % is the most proven stable")

# ---- 1. bucks
b = draw("bucks")
figures = ["pp(+3V3)", "max(I(L1))", "pp(+1V2)", "max(I(L2))"]
span = {"step": "4n", "stop": "300u", "start": "290u"}
asis = runs(b, "tran", span, figures, {"V1": [4.6, 5.25]})
worst = runs(b, "tran", span, figures, {"V1": [5.25], "L1": ["1.54u"], "L2": ["1.54u"], "C6": ["22u", "11u"]})
for net, coil, amps in (("+3V3", "L1", 0.85), ("+1V2", "L2", 0.3)):
    for r in asis:
        row(f"{net} ripple, VIN {r['V1']} V", 1e3 * r[f"pp({net})"], "mVpp", source="no datasheet limit; intent's window is 230 / 80 mV")
        row(f"{coil} peak at {amps} A, VIN {r['V1']} V", r[f"max(I({coil}))"], "A", 3, source="TLV62569 ILIM 3 A typ.; coil isat 3.3 A (intent)")
    row(f"{coil} peak, VIN 5.25 V, L -30 %", worst[0][f"max(I({coil}))"], "A", 3, source="the same")
row("+3V3: capacitors with C7 left out", farad["+3V3"] - 22, "uF", 52.8, source="the same")
row("+3V3 ripple with C7 left out, L -30 %", 1e3 * worst[1]["pp(+3V3)"], "mVpp")

# ---- 2. host port
board = {"c5v": round(farad["+5V"] / 2, 1), "watts": round(3.318 * .85 / .9 + 1.2 * .31 / .85, 2), "amps": 0.155, "ron": 0.154, "tflt": "6m"}
figures = ["max(+5V)", "min(+5V)", "final(+5V)", "final(VBUS_HOST)", "min(I(V1))", "final(I(V1))", "min(HOST_FAULT)", "cross(VBUS_HOST, 4)"]
span = {"step": "10u", "stop": "15m"}
strong = runs(draw("host", ilim=1.05, tr="0.4m", **board), "tran", span, figures, {"V1": [5, 4.75], "V4": [0.5]})
weak = runs(draw("host_weak", "host", ilim=0.65, tr="0.7m", **board), "tran", span, figures, {"V1": [5], "V4": [0.5], "C74": ["180u"]})
for r in strong:
    at = f"source {r['V1']} V"
    row(f"+5V before the port is on, {at}", r["max(+5V)"], "V")
    row(f"+5V lowest while it charges, {at}", r["min(+5V)"], "V", 3.55, True, "TLV62569 eq. 1: 3.384 + 0.85 x (0.1 + 0.1); TPS7A20: 3.35 + 0.145")
    row(f"  the same for U10 and U12, {at}", r["min(+5V)"], "V", 4.5, True, "TPD12S016 VCC5V, TPS2051C VIN: 4.5 V min.")
    row(f"+5V with 0.5 A out, {at}", r["final(+5V)"], "V", 4.5, True, "the same")
    row(f"VBUS_HOST with 0.5 A out, {at}", r["final(VBUS_HOST)"], "V", 4.4, True, "intent, VBUS_HOST min")
    row(f"from the USB-C source with 0.5 A out, {at}", -r["final(I(V1))"], "A", 1.5, source="the least offer the firmware switches the port on for")
    row(f"  its peak while C74 charges, {at}", -r["min(I(V1))"], "A", 1.5, source="the same")
row("time to 4 V, IOS 0.65 A, C74 +20 %", 1e3 * weak[0]["cross(VBUS_HOST, 4)"] - 1, "ms", 6, source="TPS2051C tFLT 6 ms min.: later, a false fault")
row("  lowest HOST_FAULT in that run", weak[0]["min(HOST_FAULT)"], "V", 2.31, True, "STM32F072 VIH 0.7 x VDD")

# ---- 4. filters, with half of the capacitance and with a 1 ohm R18
f = runs(draw("filters"), "ac", {"points": 100, "fstart": 10, "fstop": "100meg"},
         ["gain(VCCPLL, 1.5M)", "peak(PVDD)", "f_peak(PVDD)", "gain(PVDD, 1.5M)", "peak(PVDD_TANTALUM)", "bandwidth(LINE)", "gain(LINE, 20k)"],
         {"R18": [100, 1], "C40": ["2.35u"], "C63": ["4.7u", "2.35u"], "C93": ["2.35u"], "R93": [0.001, 0.47]})
row("PLL filter at 1.5 MHz, C40 halved", f[0]["gain(VCCPLL, 1.5M)"], "dB")
row("  with 1 ohm for R18", f[4]["gain(VCCPLL, 1.5M)"], "dB")
for i, how in ((0, "as drawn"), (2, "C63 halved"), (1, "0.47 ohm added"), (3, "0.47 ohm added, C63 halved")):
    row(f"PVDD ferrite, {how}: peak", f[i]["peak(PVDD)"], "dB", 3, source="a rule of thumb, no datasheet limit")
    if i in (0, 2):
        row("  at", f[i]["f_peak(PVDD)"] / 1e3, "kHz")
    row("  gain at 1.5 MHz", f[i]["gain(PVDD, 1.5M)"], "dB")
row("PVDD with 22 uF tantalum added: peak", f[0]["peak(PVDD_TANTALUM)"], "dB", 3, source="TFP410 7.3 asks for it")
row("line out: -3 dB", f[0]["bandwidth(LINE)"] / 1e3, "kHz", 20, True, "audio band")
row("  gain at 20 kHz", f[0]["gain(LINE, 20k)"], "dB")

# ---- 3. power-up, and the filters once more, on the board's own schematic
intent = json.loads((HERE.parent / "design" / "intent.json").read_text())
analog = json.loads((HERE / "analog.json").read_text())
ramps = analog["analog"]["startup"]["rails"]
for how in ("measured order", "+3.3VA before +3V3"):
    d = ask("check", analog={"schematic_path": SCH, "intent": intent | analog})
    for x in d["findings"]:
        if how == "measured order" or x["check"] == "startup_pin":
            lo, hi = x["want"]
            least = x["check"] == "ac_atten"
            row(f"{x['check']} {x['item']}" + (f" ({how})" if x["check"] == "startup_pin" else ""), x["value"], x["unit"],
                float(lo if least else hi), least, x["what"] if x["check"] == "startup_pin" else "")
            assert (rows[-1][3] == "ok") == x["ok"] or x["check"] in ("ac_gain", "ac_f3db"), x
    rows += [("not judged", str(n), "", "", "") for n in d["needs"]] + [("note", "", "", "", n) for n in d.get("notes", []) if how == "measured order"]
    ramps["+3.3VA"], ramps["+3V3"] = ramps["+3V3"], ramps["+3.3VA"]

for a in [("what", "result", "limit", "", "limit from"), *rows]:
    print(f"{a[0]:<52} {a[1]:>12} {a[2]:>8} {a[3]:<5} {a[4]}")

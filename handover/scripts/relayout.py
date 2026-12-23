"""relayout.py <sheet>: draw a saved single sheet again with auto_layout_schematic, its connections
taken from its own netlist; print findings before/after and whether the nets (pins) are the same."""
import sys, json, collections, time
sys.path.insert(0, "/repo")
from kicad_mcp import sch_drawing_check as D, sch_autoplace as A, schematic as SC, sexpr as S, sch_nets
from kicad_mcp.sync import get_netlist
p = sys.argv[1]
def nets():
    return sorted(tuple(sorted(q for q in n["pins"] if not q.startswith("#"))) for n in get_netlist(p)["nets"])
def named():
    return {n["name"]: sorted(q for q in n["pins"] if not q.startswith("#")) for n in get_netlist(p)["nets"]}
before, names = nets(), named()
cnt = lambda: dict(collections.Counter(i["kind"] for i in D.check_drawing(p)["issues"]))
print("before", cnt(), flush=True)
s = SC.Sch(p)
rails = {str(SC._prop(t, "Value")) for _, _, t in s.placed() if str(S.first(t, "lib_id")[1]).startswith("power:")} - {"PWR_FLAG"}
flags = [q["pin"] for _, _, t in s.placed() if str(S.first(t, "lib_id")[1]).endswith("PWR_FLAG") for q in SC._pin_positions(s, t)]
marks = {(round(float(S.first(nc, "at")[1]), 2), round(float(S.first(nc, "at")[2]), 2)) for nc in S.find(s.tree, "no_connect")}
nc = [q["pin"] for _, _, t in s.placed() for q in SC._pin_positions(s, t) if (round(q["x_mm"], 2), round(q["y_mm"], 2)) in marks]
power = {n: ps for n, ps in names.items() if n.lstrip("/") in rails and ps}
power = {n.lstrip("/"): ps for n, ps in power.items()}
sig = {n.lstrip("/"): ps for n, ps in names.items() if n.lstrip("/") not in rails and len(ps) > 1}
import re
clean = lambda n: n if re.fullmatch(r"[A-Za-z0-9_+\-./]+", n) else "N_" + re.sub(r"[^A-Za-z0-9_]", "_", n).strip("_")
sig = {clean(n): ps for n, ps in sig.items()}
print(len(sig), "nets", len(power), "rails", len(nc), "nc", flush=True)
t = time.time()
r = A.auto_layout_schematic(p, sig, power, nc)
print({k: r[k] for k in ("paper", "wired", "labelled", "variant")}, [(x["variant"], x["cost"]) for x in r["tried"]], round(time.time() - t), "s", flush=True)
keep = {n: ps[0] for n, ps in sig.items() if not n.startswith("N_Net") and not n.startswith("unconnected")}
try:
    sch_nets.name_nets(p, {pin: n for n, pin in keep.items()})
except Exception as e:
    print("name_nets:", str(e)[:200])
A.tidy_fields(p)
print("after", cnt(), "pin groups same:", nets() == before, "names same:", named() == names)
d = [n for n in names if named().get(n) != names[n]]
print("differs:", d[:8])

"""nx_nets.py <example folder holding build.py and NodeX-F407/>: every net build.py asks for must be
one net of the built schematic with exactly its pins; NC pins alone; no net left over."""
import importlib.util, json, sys
from pathlib import Path
folder = Path(sys.argv[1]).resolve()
spec = importlib.util.spec_from_file_location("nxbuild", folder / "build.py")
b = importlib.util.module_from_spec(spec); spec.loader.exec_module(b)
out = folder / b.NAME
from kicad_mcp.sync import get_netlist
pins_of = {ref: b.pin_numbers(out / f"{b.P[ref][3]}.kicad_sch", ref) for ref in b.P}
def resolve(pin):
    ref, x = pin.split(".", 1)
    return [f"{ref}.{n}" for n in dict.fromkeys(pins_of[ref][x])]
want = {name: {q for p in pins for q in resolve(p)} for name, pins in b.N.items()}
nc = {q for p in b.NC for q in resolve(p)}
got = get_netlist(str(out / f"{b.NAME}.kicad_sch"))["nets"]
real = lambda pins: {p for p in pins if not p.startswith("#")}
by_pin = {}
for n in got:
    for p in real(n["pins"]):
        by_pin[p] = n
bad = []
for name, pins in sorted(want.items()):
    nets = {id(by_pin[p]): by_pin[p] for p in pins if p in by_pin}
    missing = sorted(p for p in pins if p not in by_pin)
    if missing:
        bad.append(f"{name}: pins on no net {missing}")
    if len(nets) > 1:
        bad.append(f"{name}: split over {sorted(n['name'] for n in nets.values())}")
    for n in nets.values():
        extra = sorted(real(n["pins"]) - pins)
        if extra:
            bad.append(f"{name}: net {n['name']} also holds {extra}")
        if len(nets) == 1 and n["name"].lstrip("/").split("/")[-1] != name:
            bad.append(f"{name}: is called {n['name']}")
for p in sorted(nc):
    if p in by_pin and len(real(by_pin[p]["pins"])) > 1:
        bad.append(f"NC pin {p} is on {by_pin[p]['name']}")
multi = [n for n in got if len(real(n["pins"])) > 1 or any(p in {q for s in want.values() for q in s} for p in real(n["pins"]))]
print(json.dumps({"asked_nets": len(want), "asked_pins": sum(map(len, want.values())), "nc_pins": len(nc),
                  "netlist_nets": len(got), "netlist_nets_with_asked_pins": len(multi), "wrong": bad}, indent=1))

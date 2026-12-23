"""nn_check.py <root .kicad_sch>: net_names' pin groups against kicad-cli's netlist."""
import sys, json
from kicad_mcp.sch_net_names import net_names, names_of_one_kind
from kicad_mcp.sync import _read_netlist
root = sys.argv[1]
mine = {frozenset(n["pins"]) for n in net_names(root) if n["pins"]}
kicad = {frozenset(f"{r}.{p}" for r, p in n["nodes"] if not r.startswith("#")) for n in _read_netlist(root)[1]}
kicad.discard(frozenset())
print(json.dumps({"mine": len(mine), "kicad": len(kicad), "only_mine": [sorted(x)[:6] for x in mine - kicad][:8],
                  "only_kicad": [sorted(x)[:6] for x in kicad - mine][:8],
                  "pairs": names_of_one_kind(root)}, indent=0)[:3000])

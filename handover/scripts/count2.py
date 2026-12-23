"""count2.py <code> <root> [-v kind,...]: per sheet and total, by kind."""
import sys, collections
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from kicad_mcp import sch_drawing_check as D, hierarchy as H
root = sys.argv[2]; show = sys.argv[4].split(",") if len(sys.argv) > 4 else []
tot = collections.Counter()
for n in H.tree(H.project_root(root)):
    f = Path(n["file"]); c = collections.Counter()
    for i in D._sheet(f, 1.27, "left_to_right", 0.75, 0, 38.1):
        c[i["kind"]] += 1
        if i["kind"] in show: print("   ", f.stem, i["kind"], i["what"][:150])
    tot.update(c); print(f.stem, sum(c.values()), dict(c))
print("TOTAL", sum(tot.values()), dict(tot))

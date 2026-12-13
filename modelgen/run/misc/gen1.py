import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import svdrepl as G
G.ENUMS = json.loads((Path(sys.argv[1]) / "enums.json").read_text())
cat = json.loads((Path(sys.argv[1]) / "classes.json").read_text())
R = Path("renode/renode_1.17.1-portable/platforms/cpus")
P = [(R / l.split("\t")[0], Path(l.split("\t")[1])) for l in Path(sys.argv[1], "pairs.tsv").read_text().splitlines() if l]
for repl, svd in P:
    if repl.stem not in sys.argv[2:]: continue
    dev = (G.read_svd(svd)["name"] or "").upper()
    known = G.learn([(r, s) for r, s in P if r != repl and (G.read_svd(s)["name"] or "").upper() != dev])
    m, miss = G.generate(svd, known, cat)
    print("==", repl.stem, dev)
    for n, g in sorted(m["peripherals"].items(), key=lambda t: t[1]["addr"]):
        print(f"  {n:12s} {g['type']:35s} {g['addr']:08X} {g['irqs']} {g['props']} {g.get('links')} {g['from']}")
    print("  MISSING", miss)

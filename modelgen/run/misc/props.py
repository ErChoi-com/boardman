import json, sys, collections
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import svdrepl as G
R = Path("renode/renode_1.17.1-portable/platforms/cpus")
P = [(R / l.split("\t")[0], Path(l.split("\t")[1])) for l in Path(sys.argv[1], "pairs.tsv").read_text().splitlines() if l]
known = G.learn(P)
c = collections.defaultdict(collections.Counter)
for k in known:
    for p, v in k["props"].items():
        if p in sys.argv[2:]: c[(p, k["type"].split(".")[0])][(v, k["type"], k["chip"])] += 1
for k, v in c.items(): print(k, dict(v))

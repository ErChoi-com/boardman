import json, sys
from pathlib import Path
sys.path.insert(0, "gen_stml")
import svdrepl as G
R = Path("renode/renode_1.17.1-portable"); cpus = R/"platforms"/"cpus"
P = [(cpus / l.split("\t")[0], Path(l.split("\t")[1])) for l in Path("gen_stml/pairs.tsv").read_text().splitlines() if l]
chip, per = sys.argv[1], sys.argv[2]
repl, svd = next((r,s) for r,s in P if r.stem == chip)
dev = (G.read_svd(svd)["name"] or "").upper()
known = G.learn([(r, s) for r, s in P if r != repl and (G.read_svd(s)["name"] or "").upper() != dev])
sp = G.read_svd(svd)["peripherals"][per]
stem, idx = G._stem(per)
sc = sorted(((G._jaccard(sp["regs"], k["regs"]) + (0.01 if k["stem"]==stem else 0), k["chip"], k["renode_name"], k["type"], k["svd_name"], k["props"]) for k in known), key=lambda t: -t[0])
for s in sc[:int(sys.argv[3]) if len(sys.argv)>3 else 6]: print(f"{s[0]:.3f}", *s[1:])

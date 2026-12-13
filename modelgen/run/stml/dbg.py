import json, sys
from pathlib import Path
sys.path.insert(0, "gen_stml")
import svdrepl as G
G.ENUMS = json.loads(Path("gen_stml/enums.json").read_text())
R = Path("renode/renode_1.17.1-portable")
cpus = R/"platforms"/"cpus"
P = [(cpus / l.split("\t")[0], Path(l.split("\t")[1])) for l in Path("gen_stml/pairs.tsv").read_text().splitlines() if l]
cat = json.loads(Path("gen_stml/classes.json").read_text())
chip = sys.argv[1]
repl, svd = next((r,s) for r,s in P if r.stem == chip)
dev = (G.read_svd(svd)["name"] or "").upper()
known = G.learn([(r, s) for r, s in P if r != repl and (G.read_svd(s)["name"] or "").upper() != dev])
m, miss = G.generate(svd, known, cat)
S = G.read_svd(svd)
ship = G.read_repl(repl)
byaddr = {e["addr"]: (n, e) for n, e in ship.items() if e.get("addr") is not None}
for n, g in sorted(m["peripherals"].items(), key=lambda t: t[1]["addr"]):
    s = byaddr.get(g["addr"])
    print(f"{n:14s} {g['addr']:08X} {g['type']:34s} {g['from']:40s} | ship: {s[0] if s else '-'} {s[1]['type'] if s else ''} {s[1]['irqs'] if s else ''} gen {g['irqs']}")
print("MISSING", miss)
for n, e in ship.items():
    if e.get("addr") is not None and e["addr"] not in {g["addr"] for g in m["peripherals"].values()}:
        print("ship-not-gen", n, hex(e["addr"]), e["type"], "svd:", [k for k,p in S["peripherals"].items() if p["base"]==e["addr"]])

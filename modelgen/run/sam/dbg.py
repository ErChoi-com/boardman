import sys,json;sys.path.insert(0,sys.argv[1]);import svdrepl as G
from pathlib import Path
G.ENUMS=json.loads(Path(sys.argv[1],'enums.json').read_text())
cat=json.loads(Path(sys.argv[1],'classes.json').read_text())
R=Path('renode/renode_1.17.1-portable/platforms/cpus')
P=[(R/l.split('\t')[0],Path(l.split('\t')[1])) for l in Path('gen/pairs.tsv').read_text().splitlines() if l]
for chip in sys.argv[2:]:
    repl,svd=[x for x in P if x[0].stem==chip][0]
    dev=(G.read_svd(svd)['name'] or '').upper()
    known=G.learn([(r,s) for r,s in P if r!=repl and (G.read_svd(s)['name'] or '').upper()!=dev])
    m,miss=G.generate(svd,known,cat)
    print(chip,'MISSING',miss)
    for n,g in sorted(m['peripherals'].items(),key=lambda t:t[1]['addr']):
        print(f"  {n:12s} {g['type']:28s} {g['from']:40s} {g['irqs']} {g['props']}")

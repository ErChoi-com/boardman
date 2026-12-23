"""ink.py: compare the drawing check's text boxes with the ink kicad-cli plots, on demo sheets.
Prints how many Reference/Value/label boxes are within 0.5 / 0.8 mm (worst edge) of the drawn extent."""
import sys, glob, re, subprocess, collections, html, os
sys.path.insert(0, '/repo')
from pathlib import Path
from kicad_mcp import schematic as SC, sch_drawing_check as D, sexpr as S
names = ('pic_programmer', 'power_supply', 'royer1', 'laser_driver', 'ecc83-pp', 'StickHub', 'multichannel_mixer', 'm1', 'rectifier', 'One-Air-Max', 'kit-dev-coldfire-xilinx_5213')
tot = collections.Counter(); ex = []; widths = []
for n in names:
    f = '/s/work/m1/sensenode.kicad_sch' if n == 'm1' else next(iter(glob.glob(f'/s/swarm/cp*/run/d_{n}/{n}.kicad_sch')), None)
    if not f: continue
    o = f'/s/work/ink/svg_{n}'
    if not glob.glob(o + '/*.svg'):
        os.makedirs(o, exist_ok=True)
        subprocess.run(['kicad-cli', 'sch', 'export', 'svg', '--no-background-color', '-o', o, f], capture_output=True)
    g = [x for x in glob.glob(o + '/*.svg') if Path(x).stem == Path(f).stem]
    if not g: continue
    dr = collections.defaultdict(list)
    for d, b in re.findall(r'<g class="stroked-text"><desc>(.*?)</desc>(.*?)</g>', open(g[0]).read(), re.S):
        P = [(float(a), float(c)) for p in re.findall(r' d="([^"]*)"', b) for a, c in re.findall(r'([-\d.]+)[ ,]([-\d.]+)', p)]
        if P: dr[html.unescape(d)].append((min(p[0] for p in P), min(p[1] for p in P), max(p[0] for p in P), max(p[1] for p in P)))
    s = SC.Sch(f)
    value = {}
    for sy in S.find(s.tree, 'symbol'):
        r = [str(p[2]) for p in S.find(sy, 'property') if p[1] == 'Reference']
        v = [str(p[2]) for p in S.find(sy, 'property') if p[1] == 'Value']
        if r and v: value.setdefault(r[0], v[0])
    segs, labels = D._wires_and_labels(s.tree)
    boxes = [(ref, kind, b, ref if kind == 'Reference' else value.get(ref, '')) for ref, kind, b in D._text_boxes(s.tree)]
    boxes += [(nm, 'label', b, nm.split(' ', 1)[1]) for nm, _, b in D._label_boxes(labels)]
    for ref, kind, b, t in boxes:
        c = dr.get(t) or ([d for k in dr for d in dr[k] if k.rstrip('ABCDEF') == t] if kind == 'Reference' else [])
        if not c: tot[kind, 'not found'] += 1; continue
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        d = min(c, key=lambda d: abs((d[0] + d[2]) / 2 - cx) + abs((d[1] + d[3]) / 2 - cy))
        # how far the ink sticks out of the box (must be ~0), and how much bigger the box is than the ink
        out = max(b[0] - d[0], b[1] - d[1], d[2] - b[2], d[3] - b[3], 0)
        slack = max(d[0] - b[0], d[1] - b[1], b[2] - d[2], b[3] - d[3])
        tot[kind, 'ink outside box by >0.2' if out > 0.2 else 'box wider than ink by >0.6' if slack > 0.6 else 'ok'] += 1
        if out > 0.2: ex.append((n, ref, kind, t, [round(v, 1) for v in b], [round(v, 1) for v in d]))
        if kind != 'label' and max(d[2] - d[0], d[3] - d[1]) > 0: widths.append((t, max(b[2] - b[0], b[3] - b[1]) - max(d[2] - d[0], d[3] - d[1]), min(b[2] - b[0], b[3] - b[1])))
for k in sorted(tot): print(k, tot[k])
for e in ex[:int(sys.argv[1]) if len(sys.argv) > 1 else 8]: print(e)
import json; json.dump(widths, open('/s/work/ink/widths.json', 'w'))

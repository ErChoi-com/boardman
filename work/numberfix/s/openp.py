"""Every demo sheet alone: the pins _Conn joins against KiCad's netlist of that sheet with its sub-sheet boxes taken out."""
import sys, re, glob, pathlib, tempfile, subprocess, collections, shutil, os
sys.path.insert(0, sys.argv[1])
from kicad_mcp import schematic as SC, sexpr as S, sch_project_more as M, check_voltages as CV
assert M.__file__.startswith(sys.argv[1]), M.__file__
only = sys.argv[2:] 
src = sorted(set(glob.glob('/usr/share/kicad/demos/**/*.kicad_sch', recursive=True) + glob.glob('/usr/share/kicad/template/**/*.kicad_sch', recursive=True) + glob.glob('/repo/examples/**/*.kicad_sch', recursive=True)))
tot = collections.Counter()
for f in src:
    if only and not any(o in f for o in only): continue
    d = pathlib.Path(tempfile.mkdtemp()); out = d / 'x.kicad_sch'
    t = pathlib.Path(f).read_text(encoding='utf-8')
    for kind in ('sheet',):
        for s, e in reversed(list(S.top_level_blocks(t, kind))): t = t[:s] + t[e:]
    n = 0; fu = (re.search(r'^\t\(uuid "([^"]+)"', t, re.M) or [0,''])[1]
    for s, e in reversed(list(S.top_level_blocks(t, 'symbol'))):
        b = t[s:e]
        own = None
        for a, z in reversed(list(S.top_level_blocks(b, 'instances'))):
            r = [str(S.first(q,'reference')[1]) for pr in S.find(S.parse(b[a:z]),'project') for q in S.find(pr,'path') if str(q[1])[1:]==fu]
            own = own or (r[0] if r else None); b = b[:a] + b[z:]
        if own: b = re.sub(r'(\(property\s+"Reference"\s+")((?:[^"\\]|\\.)*)"', lambda m: m[1]+own+'"', b, count=1)
        m = re.search(r'(\(property\s+"Reference"\s+")((?:[^"\\]|\\.)*)"', b)
        if m and '?' in m[2]:
            n += 1; b = b[:m.start()] + m[1] + m[2].replace('?', str(9000 + n)) + '"' + b[m.end():]
        t = t[:s] + b + t[e:]
    out.write_text(t, encoding='utf-8')
    import json
    name = f.split('kicad/')[-1].replace('demos/', '')
    r = subprocess.run(['kicad-cli','sch','erc','--format','json','--severity-all','-o',str(d/'e.json'),str(out)],capture_output=True,text=True)
    if not (d/'e.json').exists(): print('##',name,'no erc'); continue
    want=set()
    for sh in json.loads((d/'e.json').read_text())['sheets']:
        for v in sh['violations']:
            if v['type']=='pin_not_connected' and (m:=re.match(r"Symbol (\S+) (?:Hidden pin|Pin) (\S+)",v['items'][0]['description'])): want.add(m[1]+'.'+m[2])
    got={p['pin'] for p in M.list_unconnected_pins(str(out))['pins']}
    tot.update(sheets=1,erc=len(want),ours=len(got),missed=len(want-got),extra=len(got-want))
    if want!=got: print('##',name,'missed',sorted(want-got)[:6],'extra',len(got-want),sorted(got-want)[:6],flush=True)
    shutil.rmtree(d, ignore_errors=True)
print(dict(tot))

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
    r = subprocess.run(['kicad-cli', 'sch', 'export', 'netlist', '-o', str(d/'n.net'), str(out)], capture_output=True, text=True)
    name = f.split('kicad/')[-1].replace('demos/', '')
    if not (d/'n.net').exists(): print('##', name, 'no netlist', r.stderr[-200:]); tot['no netlist'] += 1; continue
    nt = S.parse((d/'n.net').read_text(encoding='utf-8')); net = {}
    for x in S.walk(S.first(nt, 'nets'), 'net'):
        for nd in S.find(x, 'node'): net[f"{S.first(nd,'ref')[1]}.{S.first(nd,'pin')[1]}"] = str(S.first(x, 'name')[1])
    try: c = M._Conn(SC.Sch(str(out)), by_name=True)
    except Exception as ex: print('##', name, 'EXC', type(ex).__name__, ex); tot['exc'] += 1; continue
    comp = {}; dup = set()
    for p, node, power in c.pins:
        if power or p['pin'].startswith('#'): continue
        r_ = c.find(node)
        if comp.get(p['pin'], r_) != r_: dup.add(p['pin'])
        comp[p['pin']] = r_
    gone = sorted(set(net) - set(comp)); extra = sorted(set(comp) - set(net))
    k_of, c_of = collections.defaultdict(set), collections.defaultdict(set)
    for p in set(net) & set(comp): k_of[net[p]].add(comp[p]); c_of[comp[p]].add(net[p])
    false = {a: v for a, v in c_of.items() if len(v) > 1}; miss = {a: v for a, v in k_of.items() if len(v) > 1}
    tot.update(sheets=1, pins=len(net), gone=len(gone), false=len(false), missing=len(miss), extra=len(extra), dup=len(dup))
    unread = getattr(c, 'unread', [])
    if gone or false or miss or extra or unread:
        print('##', name, len(net), 'pins; not in _Conn', len(gone), gone[:6], '; only in _Conn', len(extra), extra[:6], '; false joins', len(false), '; not joined', len(miss), '; dup', len(dup), 'unread', unread)
        for a, v in list(false.items())[:5]: print('    FALSE', sorted(v)[:5], sorted(p for p in comp if comp[p] == a)[:8])
        for a, v in list(miss.items())[:5]: print('    MISS', a, [sorted(p for p in comp if comp[p] == q)[:4] for q in list(v)[:4]])
    shutil.rmtree(d, ignore_errors=True)
print(dict(tot))

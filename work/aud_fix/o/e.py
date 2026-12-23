import sys,collections,re
sys.path.insert(0,sys.argv[1]); sys.path.insert(0,'/o')
import kicad_mcp,pcbnew
from kicad_mcp import edge_check as E
b=pcbnew.NewBoard('/tmp/e.kicad_pcb'); keep=[]
for lib in E.EDGE_LIBS:
    for f in sorted((E.FOOTPRINT_DIR/f'{lib}.pretty').glob('*.kicad_mod')):
        fp=pcbnew.FootprintLoad(str(f.parent),f.stem); fp.SetFPID(pcbnew.LIB_ID(lib,f.stem)); b.Add(fp); keep.append(fp)
pcbnew.SaveBoard('/tmp/e.kicad_pcb',b); B=pcbnew.LoadBoard('/tmp/e.kicad_pcb')
c=collections.defaultdict(list)
for fp in B.GetFootprints():
    n=E._mouth(fp); k='mouth' if n else 'above' if E._from_above(fp) else 'unknown'
    c[k].append((fp.GetFPIDAsString(),fp.GetLibDescription()[:130]))
for k,v in c.items(): print(k,len(v))
for r in c['above']:
    if 'vertical' not in r[0].lower(): print('ABOVE',r)
for r in c['unknown']: print('UNK',r)
for r in c['mouth']:
    if re.search('vert|top.?entry|straight',r[0]+r[1],re.I): print('MOUTH?',r)

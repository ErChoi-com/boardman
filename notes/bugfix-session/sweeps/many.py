import sys,re,zipfile,tempfile,time,collections; sys.path[:0]=['/w','/w/tests']
from pathlib import Path
import test_exports as T
from kicad_mcp import exports as X
w=Path(tempfile.mkdtemp()); d=T._design(w)
def one(kind,fmt):
    f={'fab':lambda:X.export_fabrication(d['board'],fmt)['file'],'3d':lambda:X.export_3d(d['board'],format=fmt)['file'],'net':lambda:X.export_netlist(d['schematic'],fmt)['file'],
       'bom':lambda:X.export_bom(d['schematic'])['file'],'plot':lambda:X.export_board_plot(d['board'],fmt,layers=['F.Cu'])['files'][0],'sch':lambda:X.export_schematic(d['schematic'],fmt)['files'][0]}[kind]()
    p=Path(f)
    if p.suffix=='.zip':
        with zipfile.ZipFile(p) as z: return sorted((n,T._norm(z.read(n).decode('utf-8','replace'))) for n in z.namelist())
    if fmt=='step': return T._step_digest(T._norm(T._step_text(p)))
    if fmt=='glb':
        import json
        j=T._glb(p); g=j.get('asset',{}).get('extras',{}).pop('generated_at',None); return (json.dumps(j,sort_keys=True),len(p.read_bytes()),)
    return T._norm(T._pdf_text(p.read_bytes()) if fmt=='pdf' else p.read_bytes().decode('latin-1'))
for k,f in T._DET:
    t=time.time(); a=one(k,f); diffs=collections.Counter(); n=0
    while time.time()-t<35 and n<40:
        b=one(k,f); n+=1
        if (x:=T._first_difference(a,b)): diffs[x[:420]]+=1
    print('##',k,f,n,'exports',len(repr(a)),'chars; differ:',sum(diffs.values()),list(diffs.items())[:2],flush=True)

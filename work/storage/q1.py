import sys,tempfile,os,re; sys.path.insert(0,'/repo')
from pathlib import Path
from kicad_mcp import project,app,schematic as SC,hierarchy as HY,board as BD,storage,rules as RL
import pcbnew
d=Path(tempfile.mkdtemp()); r=project.create_project(str(d),'t'); f=Path(r['schematic'])
f.write_bytes(f.read_bytes().replace(b'\n',b'\r\n'))
def c(t): x=f.read_bytes(); print(t,x.count(b'\r\n'),x.count(b'\n'),x.count(b'\r\r'))
c('start'); SC.add_symbol(str(f),'Device:R',50,50); c('symbol'); HY.add_sheet(str(f),'S',file='c.kicad_sch'); c('sheet')
x=f.read_bytes(); i=re.search(rb'(?<!\r)\n',x); print(i and x[max(0,i.start()-150):i.end()+60])
b=r['board']; prl=d/'t.kicad_prl'; print('prl new project',prl.exists())
for cont in (None,b'{"meta":{"filename":"t.kicad_prl","version":3}}',b'{"meta":{"filename":"t.kicad_prl","version":5},"board":{"active_layer":3}}'):
    prl.unlink(missing_ok=True)
    if cont: prl.write_bytes(cont)
    app.drop_boards([b]); BD.add_text(b,'x',5,5); print('add_text',cont,'->',prl.exists() and prl.read_bytes()==cont, prl.exists())
    RL.set_net_class(b,'N%d'%len(cont or ''),track_width_mm=.5); print('  net class ->',prl.exists() and prl.read_bytes()==cont,prl.exists())

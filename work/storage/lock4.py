import os,sys,tempfile,subprocess; sys.path.insert(0,'/repo')
from pathlib import Path
from kicad_mcp import project,app,board,schematic
d=Path(tempfile.mkdtemp(dir='/small')); r=project.create_project(str(d),'p'); b=r['board']; board.add_text(b,'x',5,5); schematic.add_symbol(r['schematic'],'Device:R',50,50); app.forget()
f=open('/small/fill','wb',0)
try:
    while True: f.write(b'x'*4096)
except OSError: pass
f.close(); lk=d/'~p.kicad_pro.lck'
def run(n,a):
    x=subprocess.run(a,capture_output=True,text=True); print(n,x.returncode,'lock',lk.exists(),sorted(p.name for p in d.iterdir() if p.name[0]=='~')); 
    for p in d.glob('~*'): p.unlink()
run('worker',[sys.executable,'/repo/kicad_mcp/_fill_worker.py',b])
run('drc',['kicad-cli','pcb','drc','-o','/tmp/o.json',b]); run('erc',['kicad-cli','sch','erc','-o','/tmp/o.json',r['schematic']]); run('gerber',['kicad-cli','pcb','export','drill','-o','/tmp/',b])

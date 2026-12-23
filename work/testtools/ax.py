import sys,tempfile,os,time,threading,subprocess,warnings; sys.path[:0]=['/repo']
import kicad_mcp
from pathlib import Path
from kicad_mcp import board as B, project as PJ
from kicad_mcp.project import create_project
b=create_project(tempfile.mkdtemp(),'t')['board']
for i,(x,y) in enumerate(((110,120),(113,130),(140,170))): B.place_footprint(b,'Resistor_SMD:R_0603_1608Metric',f'R{i+1}','1k',x,y)
pos=lambda r:[(f['x_mm'],f['y_mm']) for f in r]
for a in ('X','diagonal'): 
    try: print(a,pos(B.distribute_footprints(b,['R1','R3','R2'],a)))
    except Exception as e: print(a,repr(e))
print('dup',pos(B.distribute_footprints(b,['R1','R1','R2'],'x')))
try: print(PJ.open_in_kicad(b))
except Exception as e: print('open',repr(e))
# is a dropped Popen reaped?
PJ.KICAD_BIN=Path(tempfile.mkdtemp()); e=PJ.KICAD_BIN/'pcbnew.exe'; e.write_text('#!/bin/sh\nreadlink /proc/$$/fd/0 > /tmp/fd0\n'); e.chmod(0o755)
PJ.open_in_kicad(b); time.sleep(.5)
z=lambda: subprocess.run('ps -eo stat,comm 2>/dev/null | grep -c "^Z" || true',shell=True,capture_output=True,text=True).stdout.strip()
def zomb():
    n=0
    for p in Path('/proc').glob('[0-9]*/stat'):
        try: s=p.read_text().rsplit(')',1)[1].split()
        except OSError: continue
        n+= s[0]=='Z' and s[1]==str(os.getpid())
    return n
print('zombies after exit',zomb()); 
for _ in range(5): PJ.open_in_kicad(b); time.sleep(.1)
print('after five more',zomb()); time.sleep(.2); subprocess.run(['true']); print('after any later subprocess',zomb())
print('child stdin', open('/tmp/fd0').read().strip(), '| server stdin', os.readlink('/proc/self/fd/0'))
# bench.Renode with a fake monitor that ignores quit
from kicad_mcp import bench as BN
f=Path(tempfile.mkdtemp())/'renode'
f.write_text('#!/usr/bin/env python3\nimport sys,time\nsys.stdout.write("(monitor) ");sys.stdout.flush()\nfor l in sys.stdin:\n    if l.startswith("quit"): time.sleep(60)\n    if l.startswith("slow"): time.sleep(3)\n    sys.stdout.write(l+"ok\\n(monitor) ");sys.stdout.flush()\n'); f.chmod(0o755)
r=BN.Renode(f); print('cmd',repr(r.cmd('version')))
t=time.time(); th=[threading.Thread(target=r.cmd,args=('slow',))]; th[0].start(); time.sleep(.3)
def late():
    time.sleep(1); 
    try: r.cmd('version')
    except Exception as e: print('cmd during close:',repr(e),f'{time.time()-t:.1f}s')
th.append(threading.Thread(target=late)); th[1].start()
r.close(); print(f'close, monitor deaf to quit, 3 s command running: {time.time()-t:.1f}s'); [x.join() for x in th]

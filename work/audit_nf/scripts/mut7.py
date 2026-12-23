import subprocess,shutil
from pathlib import Path
T='tests/test_bus_checks.py'
for k,a,b in (('P1 pull-up limits 1.4-2.0k','USB_PULLUP = (1425.0, 1575.0)','USB_PULLUP = (1400.0, 2000.0)'),('P2 rail up to 5.5 V','USB_PULLUP_RAIL = (3.0, 3.6)','USB_PULLUP_RAIL = (3.0, 5.5)'),
 ('P3 not looked for behind series part','for n in sorted(_follow(b, net, conn)[2]):','for n in [net]:'),('P4 not followed through ESD part','todo.extend((o, path + [r]) for o in on)','pass')):
    D=Path('/tmp/q_'+k[:2]); shutil.copytree('/a/wt7',D,dirs_exist_ok=True); p=D/'kicad_mcp/bus_checks.py'; t=p.read_text(); assert a in t,k; p.write_text(t.replace(a,b))
    r=subprocess.run(['python3','-m','pytest','-q','-p','no:cacheprovider',T,'-k','pullup or protection or no_chip'],cwd=D,capture_output=True,text=True)
    print(k,'CAUGHT' if r.returncode==1 else 'MISSED' if r.returncode==0 else r.returncode,[l for l in r.stdout.splitlines() if l.startswith('FAILED') or ' passed' in l],flush=True)

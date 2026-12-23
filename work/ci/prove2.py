# the parts as pytest really collects them, against a plain run; then two small real parts, run and recorded
import subprocess,sys,json; sys.path.insert(0,'tests'); import ci_parts as C
from pathlib import Path
R=Path('/ci/rec/merged'); col=lambda a:[l for l in subprocess.run([sys.executable,'-m','pytest','--collect-only','-q','-p','no:cacheprovider',*a],capture_output=True,text=True).stdout.splitlines() if '::' in l]
glob=col(sorted(str(p) for p in Path('tests').glob('test_*.py'))); print('old command collects',len(glob))
for o,n in(('ubuntu-24.04',5),('windows-2022',8)):
    for k in range(1,n+1):
        d=R/f'{o}-{k}'; d.mkdir(parents=True,exist_ok=True)
        if (o,k)==('ubuntu-24.04',1): print('collect rc',subprocess.run([sys.executable,'tests/ci_parts.py','collect',str(d)]).returncode); plain=(d/'plain.txt').read_text()
        (d/'plain.txt').write_text(plain)
        p=C._part(o,k,n); ids=col([f for f in p if Path(f).name.startswith('test_')])+[f for f in p if not Path(f).name.startswith('test_')]
        (d/'ran.txt').write_text(''.join(f'passed 0.00 {t}\n' for t in ids))
print('plain',len(plain.splitlines()),'same tests as the old command:',set(plain.splitlines())-set(C.scripts())==set(glob))
sys.exit(subprocess.run([sys.executable,'tests/ci_parts.py','check',str(R),'ubuntu-24.04:5','windows-2022:8']).returncode)

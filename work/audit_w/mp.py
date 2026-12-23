import sys,tempfile,textwrap
from pathlib import Path
sys.path[:0]=['/tmp/claude-0/s/507577342354/scratchpad/audit_tt/tests']
from quality import mutation as M
def go(tag,mod,tests,**kw):
    for m in ("pm","test_pm"): sys.modules.pop(m,None)
    d=Path(tempfile.mkdtemp(dir='.')).resolve(); (d/'tests').mkdir()
    (d/'pm.py').write_text(textwrap.dedent(mod).lstrip()); (d/'tests/test_pm.py').write_text(textwrap.dedent(tests).lstrip())
    r=M.run(d/'pm.py',['pm'],root=d,**kw); print('##',tag); print([(m.line,m.change,o) for m,o in r.results]); print(r.render((d/'pm.py').read_text()))
    sys.path[:]=[p for p in sys.path if str(d) not in p]
go('order dependent','''
def unchecked(x):
    return x + 1
''','''
import pm, time
SEEN=[]
def test_a():
    time.sleep(.2); SEEN.append(1); pm.unchecked(1)
def test_b():
    assert SEEN; pm.unchecked(2)
''')
go('enum, no assertion on value','''
from enum import Enum
class Mode(Enum):
    A = 1
    B = 5
def f():
    return Mode.A
''','''
import pm
def test_a(): pm.f()
''')
go('module statement that cannot be run twice','''
T = {}
def reg(n, k):
    if n in T: raise ValueError("twice")
    T[n] = k
reg("a", 3)
def f():
    return T["a"]
''','''
import pm
def test_a(): pm.f()
''')
go('flaky','''
def f(x):
    return x + 1
''','''
import pm, os
def test_a():
    pm.f(1); assert os.getpid() % 2 == BASE % 2 if False else True
''')
go('timeout is a kill','''
def f(x):
    return x + 1
''','''
import pm, os, time
t0=time.time()
def test_a():
    pm.f(1)
    if os.path.exists("/tmp/claude-0/s/507577342354/scratchpad/audit_w/slow"): time.sleep(9)
    open("/tmp/claude-0/s/507577342354/scratchpad/audit_w/slow","w").close()
''',grace=1)

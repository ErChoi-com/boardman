"""Record which kicad_mcp/modelgen functions each test file runs; compare with xref."""
import sys, os, json
sys.path[:0]=['/repo','/repo/tests']
mon=sys.monitoring; mon.use_tool_id(3,'rec')
ran=set(); direct=set()
def start(code,off):
    f=code.co_filename
    if '/repo/kicad_mcp/' in f or '/repo/modelgen/' in f:
        key=(os.path.relpath(f,'/repo')[:-3].replace('/','.'),code.co_qualname)
        ran.add(key)
        fr=sys._getframe(1).f_back
        while fr and fr.f_code.co_name=='guarded': fr=fr.f_back
        if fr and '/repo/tests/' in fr.f_code.co_filename and 'run_tests' not in fr.f_code.co_filename and 'conftest' not in fr.f_code.co_filename: direct.add(key)
    elif '/repo/' not in f: return mon.DISABLE
mon.register_callback(3,mon.events.PY_START,start); mon.set_events(3,mon.events.PY_START)
import run_tests
from quality import xref as X
from pathlib import Path
R=X.report(Path('/repo'))
sh=lambda ks: sorted(R.label(k) for k in ks)
for a in sys.argv[1:]:
    ran.clear(); direct.clear()
    import io,contextlib
    b=io.StringIO()
    with contextlib.redirect_stdout(b): run_tests.main([a])
    st={t for t,ts in R.tests.items() if any(x.split('::')[0]==f'tests/{a}.py' for x in ts)}
    T=R.repo.targets
    print('##',a,b.getvalue().strip().splitlines()[-1][:200])
    print('  ran directly, static misses:',sh((direct&T)-st))
    print('  static says, never ran:',sh((st&T)-ran), flush=True)

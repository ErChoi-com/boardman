import sys,os,ast,json,signal
sys.path[:0]=['/repo','/repo/tests']
from pathlib import Path
import kicad_mcp
from quality import mutation as M
out=[];n=0
for p in sorted(Path('/repo/kicad_mcp').rglob('*.py')):
    if not any(M._same_file(getattr(m,'__file__',None) or '',p) for m in list(sys.modules.values())): continue
    src=p.read_text(encoding='utf-8'); tree=ast.parse(src)
    ms={}
    for m in M.mutants(src):
        t=next((t for t in tree.body if min([t.lineno,*(d.lineno for d in getattr(t,'decorator_list',()))])<=m.line<=t.end_lineno),None)
        if t is not None: ms.setdefault(t.lineno,[t,0]); ms[t.lineno][1]+=1
    for ln,(t,c) in ms.items():
        if isinstance(t,(ast.FunctionDef,)) and '--all' not in sys.argv: continue
        n+=1; r,w=os.pipe(); pid=os.fork()
        if pid==0:
            signal.alarm(30)
            try: M.install(ast.parse(src),p,t.lineno); os.write(w,b'')
            except BaseException as e: os.write(w,f'{type(e).__name__}: {e}'[:200].encode())
            os._exit(0)
        os.close(w); os.waitpid(pid,0); msg=os.read(r,300).decode(); os.close(r)
        if msg: print(f'{p.name}:{ln} {type(t).__name__} mutants={c} {msg}',flush=True)
print('statements tried',n)

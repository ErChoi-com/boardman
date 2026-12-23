# strict parsing against every KiCad file in the image and the examples; and cut-short versions are refused
import sys,time,re
sys.path.insert(0,'/repo')
from pathlib import Path
from kicad_mcp import sexpr as S, storage
from collections import Counter
ok,bad=Counter(),[]; tc=tp=n=0; cut=0
for root in ('/usr/share/kicad','/repo/examples','/repo/tests/testdata'):
    for f in Path(root).rglob('*'):
        if not f.is_file() or (f.suffix not in storage._SEXPR and f.name not in storage._TABLES): continue
        try: t=f.read_text(encoding='utf-8')
        except UnicodeDecodeError: bad.append((str(f),'utf8')); continue
        a=time.time()
        try: storage.check_syntax(f,t)
        except ValueError as e: bad.append((str(f),str(e)[-90:])); continue
        b=time.time(); 
        if f.suffix!='.kicad_mod' or ok[f.suffix]%20==0:
            try: S.parse(t if f.suffix!='.kicad_dru' else '('+re.sub(r'(?m)^[ \t]*#.*$','',t)+')')
            except Exception as e: bad.append((str(f),'parse '+repr(e)[:90]))
        tp+=time.time()-b; tc+=b-a; n+=len(t); ok[f.suffix or f.name]+=1
        for k in (len(t)//2, len(t.rstrip())-1):
            if f.suffix=='.kicad_dru': continue
            try: storage.check_syntax(f,t[:k]); bad.append((str(f),'accepted cut at %d'%k))
            except ValueError: cut+=1
print(dict(ok),'refused cut files',cut,'MB',n/1e6,'check s',round(tc,1),'parse s',round(tp,1)); print(len(bad)); [print(b) for b in bad[:20]]

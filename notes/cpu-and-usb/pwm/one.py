import sys,os
W="/tmp/claude-0/s/593797101788/scratchpad/wtpwm/diag/"
src=open(W+"run.py").read().split('for m in ("now"')[0].replace("os.path.abspath(__file__)","'"+W+"run.py'")
exec(src)
from collections import Counter
for seed in (73,17):
    for m in ("now","fall"):
        os.environ["MARK"]=m; c=case(seed); o,b=one(c); e=edges(c)
        print(seed,m,c,Counter(x[1] for x in e)); 
        for x in e[:4]: print("   ",x[0],x[1],"nearest point %.3g"%x[2],["%.4g"%y for y in x[3]])

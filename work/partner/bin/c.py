#!/usr/bin/env python3
"""c.py tool '{json}' [tool '{json}' ...]   or c.py -f file.json ; -m N max chars"""
import sys,json,time,os
IO="/tmp/claude-0/s/507577342354/scratchpad/partner/io/"
LOG=IO+"../calls.log"
a=sys.argv[1:]; m=6000
if a[0]=="-m": m=int(a[1]); a=a[2:]
if a[0]=="-f": q=json.load(open(a[1]))
else: q=[{"tool":a[i],"args":json.loads(a[i+1]) if i+1<len(a) else {}} for i in range(0,len(a),2)]
q=q if isinstance(q,list) else [q]
n=time.strftime("%H%M%S")+f"{os.getpid()}"
open(IO+n+".t","w").write(json.dumps(q)); os.rename(IO+n+".t",IO+n+".req")
while not os.path.exists(IO+n+".res"): time.sleep(.05)
d=json.load(open(IO+n+".res"))
with open(LOG,"a") as f:
  for c,r in zip(q,d["calls"]): f.write(json.dumps({"id":n,"call":c,"res":r})+"\n")
for c,r in zip(q,d["calls"]):
  print(f"## {r['tool']} {'ERROR' if r.get('isError') else ''} {r['s']}s [{n}]")
  t=r.get("text") or r.get("exc") or json.dumps(r.get("tools"))
  print(t[:m]+(f"\n...[{len(t)} chars]" if len(t)>m else ""))

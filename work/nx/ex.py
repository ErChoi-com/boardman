import sys,json,subprocess,itertools,tempfile
from pathlib import Path
sys.path[:0]=['/tmp/r','/tmp/r/tests']
import test_check_board as T
from kicad_mcp import schematic as SC
w=Path(tempfile.mkdtemp()); p=T._clean(w); SC.label_pin(p["schematic"],"R1.2","OTHER")
sch=Path(p["schematic"]); pro=Path(p["project"]); base=json.loads(pro.read_text())
def erc(ex):
    d=json.loads(json.dumps(base)); d.setdefault("erc",{})["erc_exclusions"]=ex; pro.write_text(json.dumps(d))
    subprocess.run(["kicad-cli","sch","erc","--severity-all","--format","json","--units","mm","-o","/tmp/e.json",str(sch)],capture_output=True)
    r=json.loads(Path("/tmp/e.json").read_text()); return r,[(s,v) for s in r["sheets"] for v in s["violations"] if v["type"]=="multiple_net_names"]
r,m=erc([]); s,v=m[0]; print(json.dumps(v)[:700]); print(s["uuid_path"],s["path"])
a,b=[i["uuid"] for i in v["items"]]; x,y=v["items"][0]["pos"]["x"],v["items"][0]["pos"]["y"]; sp=s["uuid_path"]; root=sp.split("/")[1]
Z="00000000-0000-0000-0000-000000000000"
forms=[]
P=[(i["pos"]["x"],i["pos"]["y"]) for i in v["items"]]
paths=["","/",sp,sp+"/",sp[1:],"/"+root+"/"]
for k in (1e2,1e4,1e6):
  for (X,Y) in P:
    for ids in ([a,b],[b,a],[a,Z],[b,Z],[a,""],[b,""]):
      T3=[[]]+[[q] for q in paths]+[[q,r] for q in paths for r in paths]+[[q,r,t] for q in paths for r in paths for t in paths]
      for t in T3: forms.append("|".join(["multiple_net_names",str(round(X*k)),str(round(Y*k)),*ids,*t]))
def hit(fs):
    _,q=erc([[f,"meant"] for f in fs]); return any(z.get("excluded") and z["description"].startswith("Both") for _,z in q)
print(len(forms),flush=True); fs=forms
if not hit(fs): print("no form matches")
else:
  while len(fs)>1:
    h=fs[:len(fs)//2]; fs=h if hit(h) else fs[len(fs)//2:]
  print("MATCH",fs[0].replace(a,"MAIN").replace(b,"AUX").replace(sp,"SHEET"),hit(fs))

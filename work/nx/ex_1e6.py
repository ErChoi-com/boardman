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
for k in (1e6,):
  for n,t in {"none":["","",""],"items":["",sp,sp],"sheet":[sp,"",""],"all":[sp]*3,"slash":["/"]*3,"no":[],"itemslash":["","/"+root,"/"+root]}.items():
    for ids in ([a,b],[b,a]):
      e="|".join(["multiple_net_names",str(round(x*k)),str(round(y*k)),*ids,*t])
      _,q=erc([[e,"meant"]]); print(k,n,ids[0]==a,[(bool(z.get("excluded")),z["description"][:22]) for _,z in q],flush=True)

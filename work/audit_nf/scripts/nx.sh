cp -r /a/wt8/examples/NodeX-F407 /tmp/nx; cd /tmp/nx/NodeX-F407
kicad-cli sch export netlist --format kicadsexpr -o /tmp/nx.net NodeX-F407.kicad_sch >/dev/null
python3 - <<'P'
import re
t=open('/tmp/nx.net').read()
for m in re.split(r'\(net\s+\(code',t)[1:]:
    n=re.search(r'\(name "([^"]*)"',m)[1]; nodes=re.findall(r'\(ref "([^"]+)"\)\s*\(pin "([^"]+)"\)(?:\s*\(pinfunction "([^"]*)")?',m)
    if re.search('USB|D[MP]_|R17|R18',n) or any(r in('R17','R18','U6') for r,_,_ in nodes): print(n,nodes)
import pcbnew
b=pcbnew.LoadBoard('NodeX-F407.kicad_pcb')
for f in b.GetFootprints():
    if f.GetReference() in('R17','R18','U6','U1','J4'):
        for p in f.Pads():
            if re.search('USB|R17|R18',p.GetNetname()) : print(f.GetReference(),p.GetNumber(),p.GetNetname(),p.GetPosition())
P

# independent: kicad-cli netlist (sch) vs pads in board text vs my typed netlist; kicad-cli drc/erc; gerber diff
import re,sys,json,subprocess,os,collections,importlib.util
sys.argv=[sys.argv[0]]+sys.argv[1:]
d=sys.argv[1]; name='thnode'; W='/tmp/claude-0/s/507577342354/scratchpad/partner/work/'; IO=W+'../io/'
def x(c): return subprocess.run(['docker','exec','partner-mcp','sh','-c',c],capture_output=True,text=True)
x(f'rm -rf /io/ind; mkdir -p /io/ind; cp -r /work/{d}/{name}.kicad_* /work/{d}/*.kicad_dru /io/ind/; cd /io/ind; kicad-cli sch export netlist -o n.net {name}.kicad_sch; kicad-cli sch erc --severity-all --format json -o e.json {name}.kicad_sch; kicad-cli pcb drc --severity-all --schematic-parity --refill-zones --format json -o d.json {name}.kicad_pcb; mkdir g; kicad-cli pcb export gerbers -o g/ {name}.kicad_pcb; kicad-cli pcb export drill -o g/ --excellon-separate-th {name}.kicad_pcb')
I=IO+'ind/'
s=open(I+'n.net').read()
sch=collections.defaultdict(set)
for m in re.finditer(r'\(net\s*\(code "\d+"\)\s*\(name "([^"]*)"\)(.*?)(?=\(net\s*\(code|\Z)',s,re.S):
    for r,p in re.findall(r'\(node\s*\(ref "([^"]+)"\)\s*\(pin "([^"]+)"\)',m.group(2)): sch[m.group(1)].add((r,p))
b=open(I+name+'.kicad_pcb').read(); pcb=collections.defaultdict(set)
for m in re.finditer(r'\n\t\(footprint "[^"]*"(.*?)\n\t\)',b,re.S):
    t=m.group(1); ref=re.search(r'"Reference" "([^"]*)"',t).group(1)
    for p in re.finditer(r'\n\t\t\(pad "([^"]*)"(.*?)\n\t\t\)',t,re.S):
        n=re.search(r'\(net "([^"]*)"\)',p.group(2))
        if p.group(1): pcb[n.group(1) if n else None].add((ref,p.group(1)))
ks=set(sch)|set(pcb); bad=0
for k in sorted(ks,key=str):
    if sch.get(k,set())!=pcb.get(k,set()): bad+=1; print('NET DIFF',k,'sch-only',sch.get(k,set())-pcb.get(k,set()),'pcb-only',pcb.get(k,set())-sch.get(k,set()))
print('nets sch',len(sch),'pcb',len(pcb),'diffs',bad)
for k in sch:
    if not k.startswith('unconnected'): print(k,sorted('.'.join(q) for q in sch[k]))
e=json.load(open(I+'e.json')); print('ERC',[v['type'] for sh in e['sheets'] for v in sh['violations']])
q=json.load(open(I+'d.json')); print('DRC',collections.Counter((v['severity'],v['type']) for v in q['violations']),'open',len(q['unconnected_items']),'parity',len(q['schematic_parity']))
print('vias',b.count('\n\t(via'))

import sys; sys.path.insert(0,'/a/new')
from kicad_mcp.design_check import _Board,load_intent
s='/tmp/d/demos/jetson-agx-thor-baseboard/jetson-agx-thor-baseboard.kicad_sch'
b=_Board(s,load_intent({},s)); p=b.parts['U54']; print(p['value'],p['lib'],{k:v.get('name') for k,v in p['pins'].items()})
for n,x in b.nets.items():
    if any(r=='U54' for r,_ in x) and ('SCL' in n or 'SDA' in n or 'I2C' in n): print(n,[(r,q,b.parts.get(r,{}).get('value'),b.parts.get(r,{}).get('pins',{}).get(q,{}).get('name')) for r,q in x])

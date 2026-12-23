import tempfile,pathlib,re
from kicad_mcp import check_voltages as CV
p,k=CV._kicad_netlist('/tmp/demos/jetson-agx-thor-baseboard/jetson-agx-thor-baseboard.kicad_sch',pathlib.Path(tempfile.mkdtemp()))
print(p['U54']['lib'],p['U54']['value'],{a:(d['name'],d['net']) for a,d in p['U54']['pins'].items()})
for n in k:
    if 'I2C_{SYS}' in n or 'SYS' in n and 'I2C' in n: print(n,[(r,q,p[r]['pins'][q]['name'],p[r]['value'],p[r]['dnp']) for r,q,_ in k[n]])

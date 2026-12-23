import sys,glob,re; sys.path.insert(0,'/a/new')
from kicad_mcp.design_check import _table_vref,_VREF
# every KiCad regulator symbol, valued by its own name
for f in glob.glob('/usr/share/kicad/symbols/Regulator_*.kicad_sym'):
    L=f.split('/')[-1][:-10]
    for s in re.findall(r'\n\t\(symbol "([^"]+)"',open(f).read()):
        r=_table_vref({'value':s,'lib':L+':'+s})
        if r or re.match(r'LM317|LM1117|AMS1117|LD1117|TLV1117|LM25[79]6|LM501[78]|LMR1|TPS6213|TPS54[2345]|TPS56[23]2|XL40|MP1584',s): print(s,r)

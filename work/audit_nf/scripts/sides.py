import re,sys,glob
sys.path.insert(0,'/a/wt5')
from kicad_mcp.bus_checks import usb_side
seen={}
for f in glob.glob('/usr/share/kicad/symbols/**/*.kicad_sym',recursive=True):
    lib=f.split('/')[-1][:-10]
    for m in re.split(r'\n\t\(symbol "',open(f).read())[1:]:
        for p in set(re.findall(r'\(name "([^"]+)"',m)):
            if re.search(r'USB.*D|^D[A-Z0-9_]*[+-]|^DD?[PM]\d|^D_?[PMN]\b|_D[PM]\b',p,re.I): seen.setdefault((p,usb_side(p)),lib+':'+m.split('"')[0])
for (p,s),w in sorted(seen.items(),key=str):
    if 'FPGA' not in w: print(p,s,w)

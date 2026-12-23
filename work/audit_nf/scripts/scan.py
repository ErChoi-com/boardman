import re,sys,glob,os
sys.path.insert(0,'/a/wt4')
from kicad_mcp import check_voltages as M
SIG=("input","output","bidirectional","tri_state","open_collector")
SUS=re.compile(r"(GATE|^HO|^HG|^TG|UGATE|HDRV|DRVH|^BS|BOOT|BST|CPUMP|PUMP|^CP|^VCP|^L\d?$|^SW|LX|^PH|FLY|^CAP|^C\d|VGATE|^HS|^VB$|VPP|VGH|^VO|^OUT[+-]?$|DRAIN)",re.I)
n=0
for f in sorted(glob.glob('/usr/share/kicad/symbols/**/*.kicad_sym',recursive=True)):
    lib=os.path.basename(f)[:-10]
    if lib.startswith(('MCU','FPGA','CPU','Connector','Memory','74','4xxx','RF_Module')): continue
    t=open(f,encoding='utf-8').read()
    for m in re.split(r'\n\t\(symbol "',t)[1:]:
        name=m.split('"')[0]
        pins=re.findall(r'\(pin (\w+) \w+.*?\(name "([^"]*)"',m,re.S)
        if len(pins)<4: continue
        pu=[p for ty,p in pins if any(M._PUMP.fullmatch(x) and not(ty=='power_in' and x in("V+","V-","VS+","VS-","VS")) for x in re.sub(r'~?\{|\}','',p).upper().split('/'))]
        if pu: continue
        s=[(ty[:5],p) for ty,p in pins if ty in SIG and SUS.search(p)]
        g=[x for x in s if re.search(r'GATE|^HO|^HG|^TG|HDRV|DRVH|^BS|BOOT|BST|PUMP|^CP|^L\d?$|^SW|LX|^PH|FLY|^CAP|^C\d|^HS|^VB$|VPP',x[1],re.I)]
        if g: print(lib,name,sorted(set(g))[:6], sorted({p for ty,p in pins if ty=='power_in'})[:5])

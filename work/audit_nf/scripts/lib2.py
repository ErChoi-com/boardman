import sys,glob,re,collections
sys.path.insert(0,'/a/new')
from kicad_mcp.check_voltages import _MAIN_SUPPLY
C=collections.defaultdict(set)
for f in sorted(glob.glob('/usr/share/kicad/symbols/**/*.kicad_sym',recursive=True)):
    L=re.sub(r'.*/symbols/','',f)[:-10]; t=open(f).read()
    for m in re.split(r'\n\t\(symbol "',t)[1:]:
        s=m.split('"')[0]
        for typ,name,num in re.findall(r'\(pin (\w+) \w+.*?\(name "([^"]*)".*?\(number "([^"]*)"',m,re.S):
            if typ=='power_in' and _MAIN_SUPPLY.fullmatch(re.split(r'[^A-Z0-9]',name.strip('~{}').upper())[0]) and re.search('[^A-Za-z0-9]',name): C[name].add(L+':'+s)
for k,v in sorted(C.items()): print(k,len(v),sorted(v)[0])

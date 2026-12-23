import sys,glob,re,collections
sys.path.insert(0,'/a/new')
from kicad_mcp.bus_checks import _i2c_role
from kicad_mcp.check_voltages import _MAIN_SUPPLY
C=collections.defaultdict(list); mod=[]; ground=[]; 
for f in sorted(glob.glob('/usr/share/kicad/symbols/**/*.kicad_sym',recursive=True)):
    L=re.sub(r'.*/symbols/','',f)[:-10]; t=open(f).read()
    for m in re.split(r'\n\t\(symbol "',t)[1:]:
        s=m.split('"')[0]; pins=re.findall(r'\(pin (\w+) \w+(.*?)\(name "([^"]*)".*?\(number "([^"]*)"',m,re.S)
        for typ,hd,name,num in pins:
            r=_i2c_role(name)
            if r[0]: C[(name,)+r].append(L+':'+s+'.'+num)
        pw=[(n,num) for typ,h,n,num in pins if typ=='power_in']
        names=collections.Counter(n for n,_ in pw)
        if 'Module' in L or 'RF' in L:
            u=[(n,q) for n,q in pw if names[n]==1 and _MAIN_SUPPLY.fullmatch(re.split(r'[^A-Z0-9]',n.strip('~{}').upper())[0])]
            if len(u)>1: mod.append((L+':'+s,u))
print('--- roles'); 
for k,v in sorted(C.items(),key=lambda x:(x[0][2],x[0][0])): print(k,len(v),v[0])
print('--- modules'); [print(*x) for x in mod if 'odule' in x[0]]

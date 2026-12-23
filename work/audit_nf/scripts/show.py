import re,sys,glob
def body(s):
    for f in glob.glob('/usr/share/kicad/symbols/**/*.kicad_sym',recursive=True):
        t=open(f).read(); i=t.find(f'\t(symbol "{s}"\n')
        if i<0: continue
        j=t.find('\n\t(symbol "',i+5); m=t[i:j if j>0 else None]
        e=re.search(r'\(extends "([^"]+)"',m)
        return body(e[1]) if e else (f.split('/')[-2:],m)
    return None,''
for x in sys.argv[1:]:
    f,m=body(x); print(x,f,[(a[:4],b,c) for a,b,c in re.findall(r'\(pin (\w+) \w+.*?\(name "([^"]*)".*?\(number "([^"]*)"',m,re.S)])

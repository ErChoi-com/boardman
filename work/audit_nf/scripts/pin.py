import sys,glob,re
for q in sys.argv[1:]:
    L,s=q.split(':')
    for f in glob.glob(f'/usr/share/kicad/symbols/{L}.kicad_sym'):
        t=open(f).read(); m=[x for x in re.split(r'\n\t\(symbol "',t)[1:] if x.split('"')[0]==s]
        for x in m: print(q,re.search(r'extends "[^"]*"',x),[(b,n,a) for a,n,b in re.findall(r'\(pin (\w+) \w+.*?\(name "([^"]*)".*?\(number "([^"]*)"',x,re.S)])

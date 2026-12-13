import re,sys,glob,os
d=sys.argv[1]; pats=sys.argv[2:]
for f in glob.glob(os.path.join(d,'*.kicad_sym')):
    t=open(f,encoding='utf-8').read()
    for m in re.finditer(r'\n\t\(symbol "([^"]+)"',t):
        name=m.group(1)
        if not any(re.match(p,name) for p in pats): continue
        end=t.find('\n\t(symbol "',m.end()); blk=t[m.end():end if end>0 else len(t)]
        ext=re.search(r'\(extends "([^"]+)"',blk)
        pins=re.findall(r'\(name "([^"]*)"',blk)
        print(os.path.basename(f),name,'extends '+ext.group(1) if ext else '',sorted(set(pins)))

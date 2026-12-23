import re,sys
def structs(t):
    o={}
    for m in re.finditer(r'typedef struct\s*\{([^{}]*)\}\s*(\w+)_TypeDef;',t):
        off=0;r={}
        b=re.sub(r'/\*.*?\*/','',m[1],flags=re.S)
        for x in re.finditer(r'uint32_t\s+(\w+)(?:\[(\w+)\])?;',b):
            r[x[1]]=off; off+=4*(int(re.sub('U.*','',x[2]),0) if x[2] else 1)
        o[m[2]]=r
    return o
def bits(t,p):
    d=dict(re.findall(r'#define\s+('+p+r'_\w+?)_Pos\s+\(?(\d+)U?\)?',t)); return {k:int(v) for k,v in d.items()}
a,b=[open(f,errors='replace').read() for f in sys.argv[1:3]]
A,B=structs(a),structs(b)
for p in sys.argv[3:]:
    print('##',p); sa,sb=A.get(p,{}),B.get(p,{})
    n=lambda s:{k:v for k,v in s.items() if not k.upper().startswith('RESERVED')}
    print(' regs A',{k:hex(v) for k,v in n(sa).items()}); print(' regs B',{k:hex(v) for k,v in n(sb).items()})
    x,y=bits(a,p),bits(b,p)
    print(f' bits: A {len(x)} B {len(y)} same {sum(x[k]==y.get(k) for k in x)}'); 
    print('  moved',{k:(x[k],y[k]) for k in x if k in y and x[k]!=y[k]})
    print('  only A',sorted(x.keys()-y.keys())); print('  only B',sorted(y.keys()-x.keys()))

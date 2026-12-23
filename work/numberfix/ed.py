def edit(p,rs):
    s=open(p).read()
    for a,b in rs:
        assert s.count(a)==1,(p,s.count(a),a); s=s.replace(a,b)
    open(p,'w').write(s)
def app(p,t):
    open(p,'a').write(t)

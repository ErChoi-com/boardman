def sub(f,*prs):
    s=open(f,encoding='utf-8').read()
    for a,b in prs:
        assert s.count(a)==1,(f,s.count(a),a[:80]); s=s.replace(a,b)
    open(f,'w',encoding='utf-8').write(s)
def before(f,mark,new):
    s=open(f,encoding='utf-8').read(); assert s.count(mark)==1,(f,s.count(mark),mark); open(f,'w',encoding='utf-8').write(s.replace(mark,new+mark))

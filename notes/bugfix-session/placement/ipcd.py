exec(open('/s/aud_fab/close.py').read().split('first=None')[0])
import xml.etree.ElementTree as ET,collections
n,p=next(boards());a,b=(ex(p,'ipc2581',c) for c in 'ab')
def facts(x):
    r=ET.fromstring(x.replace('<ts>','ts').encode());T_=lambda e:e.tag.split('}')[-1]
    D={}
    for e in r.iter():
        i=e.get('id') if 'Entry' in e.tag else None
        if i:D[i]=re.sub(re.escape(i),'',ET.tostring(e,encoding='unicode'))
    c=collections.Counter()
    for e in r.iter():
        if T_(e) in('Pad','Features'):
            loc=next((f'{l.get("x")},{l.get("y")}' for l in e.iter() if T_(l)=='Location'),'')
            for q in e.iter():
                if q.get('id') in D and 'Ref' in T_(q): c[(T_(e),loc,D[q.get('id')][:700])]+=1
    return c,collections.Counter(re.sub(r'\s+',' ',v)[:400] for v in D.values())
A,DA=facts(a);B,DB=facts(b)
print('placed differences',sum((A-B).values()),sum((B-A).values()));
for k in list((A-B))[:2]+list((B-A))[:2]:print(' ',k[0],k[1],re.sub(r'\s+',' ',k[2])[:500])
print('dictionary differences',list((DA-DB).items())[:2],list((DB-DA).items())[:2])

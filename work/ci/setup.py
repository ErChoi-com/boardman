import re,sys,collections; sys.path.insert(0,'/tmp/claude-0/s/507577342354/scratchpad/ci'); import fit,datetime as D
ts=lambda l:D.datetime.fromisoformat(l[:19]).timestamp()+float('0.'+l[20:26])
def info(o):
    _,speed=fit.fit(o); sc=collections.defaultdict(list); su=[]
    for lg in sorted((fit.S/'logs').glob(f'*-{o}.log')):
        r=lg.name.split('-')[0]; first=None; cur=None
        for l in lg.open(encoding='utf-8-sig',errors='replace'):
            m=re.match(r'\S+Z ##\[group\](tests/\w+_test.py)',l)
            if first is None and re.match(r'\d{4}-',l): first=ts(l)
            if '##[group]Run "$PY" -m pytest' in l: su.append(ts(l)-first)
            if m: cur=(m[1],ts(l))
            elif cur and '##[endgroup]' in l: sc[cur[0]].append((ts(l)-cur[1])/speed[r]); cur=None
    return {k:sum(v)/len(v) for k,v in sc.items()},[round(x) for x in su],speed
if __name__=='__main__':
    for o in('ubuntu','windows'): a,b,_=info(o); print(o,{k:round(v) for k,v in a.items()},'setup s',b)

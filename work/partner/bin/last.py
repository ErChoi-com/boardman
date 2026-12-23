import json,sys
P='/tmp/claude-0/s/507577342354/scratchpad/partner/'
L=[json.loads(l) for l in open(P+'calls.log')]
for l in L[-int(sys.argv[1]):]:
    print('##',l['call']['tool'],l['res']['s'],'ERR' if l['res'].get('isError') else '')
    t=l['res'].get('text','') or l['res'].get('exc','')
    try: d=json.loads(t)
    except Exception: print(t[:2500]); continue
    if l['call']['tool']in('route_board',):
        print({k:d.get(k) for k in('routed','total','failed','nets','added','diff_pairs','seconds')}, d['drc']['by_type']); print([ (c['kind'],c.get('net'),c['value']) for c in d.get('critique',[])])
    elif l['call']['tool']=='run_drc':
        print({k:v for k,v in d.items() if k!='details'})
        for v in d['details']: print(v['type'],v['severity'],v['description'][:120],v['items'],v['at_mm'])
    else: print(json.dumps(d)[:int(sys.argv[2]) if len(sys.argv)>2 else 1500])

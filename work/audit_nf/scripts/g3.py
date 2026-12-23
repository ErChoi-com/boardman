import re
s=open('/a/scripts/g2.py').read(); exec(s[:s.index("case('clean'")].replace("[w[:200] for w in r['warnings']]","[w[:230] for w in r['warnings'] if 'link_issues' not in w and 'symbol_issues' not in w]"))
def excl(p,kinds,only_names=None):
    rep=json.loads(Path(S_(p)).with_suffix('.erc.json').read_text()); L=[]
    for s in rep['sheets']:
        for v in s['violations']:
            if v['type'] in kinds and not v.get('excluded') and (not only_names or all(any(n in i['description'] for i in v['items']) or n in v['description'] for n in only_names)):
                at=[str(round(v['items'][0]['pos'][k]*1e4)) for k in 'xy']; u=[i['uuid'] for i in v['items']]; u+=['00000000-0000-0000-0000-000000000000']*(2-len(u))
                L.append(['|'.join([v['type'],*at,*u,s['uuid_path'],s['uuid_path'] if len(v['items'])>1 else '','']),'meant'])
    pro=Path(p['project']); d=json.loads(pro.read_text()); d.setdefault('erc',{})['erc_exclusions']=L; pro.write_text(json.dumps(d)); print('   excluded',len(L),L[:1])
case_=lambda n,f,k,after=None,names=None:(lambda p:(excl(p,k,names),show(n+' EXCLUDED',p),after and (after(p),show(n+' EXCLUDED, then changed',p))))(case(n,f))
M=['multiple_net_names']
case_('MID+OTHER',lambda p:SC.label_pin(S_(p),'R1.2','OTHER'),M,lambda p:SC.label_pin(S_(p),'R1.2','THIRD'))
case_('MID+OTHER (third on other end R2.1)',lambda p:SC.label_pin(S_(p),'R1.2','OTHER'),M,lambda p:SC.label_pin(S_(p),'R2.1','THIRD'))
case_('MID+OTHER (+5V power symbol on it)',lambda p:SC.label_pin(S_(p),'R1.2','OTHER'),M,lambda p:SC.connect_power(S_(p),'R1.2','+5V'))
case_('three at once: ZED, AAA, MID',lambda p:(SC.label_pin(S_(p),'R1.2','ZED'),SC.label_pin(S_(p),'R1.2','AAA')),M)
case_('same two names in two places',lambda p:(SC.label_pin(S_(p),'R1.2','OTHER')),M,lambda p:(SC.label_pin(S_(p),'R2.1','OTHER')))
case_('power +5V+VIN',lambda p:SC.label_pin(S_(p),'R1.1','VIN'),M)
case_('open pin',lambda p:T._pin_open(S_(p)),['pin_not_connected'])
print('END')

import json,glob,os,sys
for f in sorted(glob.glob('/tmp/claude-0/s/507577342354/scratchpad/aud_whole/out/*.json')):
    r=json.load(open(f)); n=os.path.basename(f)
    if len(sys.argv)>1 and sys.argv[1] not in n: continue
    if 'EXC' in r: print(n,r['EXC'][:300]); continue
    if 'sections' in r:
        print(n,r['passed'],r.get('status'),{k:(s.get('status',s['passed']),len(s['failures']),len(s['warnings'])) for k,s in r['sections'].items()})
    else: print(n,r['ok'],[b['code']+': '+b['why'][:160] for b in r.get('blocked_by',[])],r.get('not_checked'),r.get('notes'),[ (o['dir'],o['outdated'],o['why']) for o in r.get('old_packages',[])])

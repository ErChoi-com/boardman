import subprocess,shutil,sys
from pathlib import Path
M={
'M1 range held at its low end':('check_voltages.py','dv = max(max(a[1] - b_[0], b_[1] - a[0]) for a, b_ in spans)','dv = max(abs(a[0] - b_[0]) for a, b_ in spans[:1])','test_check_voltages.py',None),
'M2 doubler not recognised':('check_voltages.py','and far in pushed','and False and far in pushed','test_check_voltages.py','switching or range or header or only_chips'),
'M3 stress gap never blocks':('stress.py','rated=rated, gap=rated)','rated=rated, gap=False)','test_check_voltages.py',None),
'M4 polarised = electrolytic':('stress.py','    if re.match(r"c_\\d{4}_", fp.lower()) and not','    if _is_polarised(info):\n        return "electrolytic"\n    if re.match(r"c_\\d{4}_", fp.lower()) and not','test_stress.py','capacitors_type'),
'M5 CapacitorType field not split':('stress.py','return _words(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(name)))','return _words(str(name))','test_stress.py','capacitors_type'),
'M6 pour between halves ignored':('layout_checks.py','if between > min(BESIDE_MIN_MM, 0.9 * length):','if False:','test_layout_checks.py','silent_pass or pour or names_no'),
'M7 floating pour is ground':('layout_checks.py','                    tied = bool(net) and any(','                    tied = True or any(','test_layout_checks.py','silent_pass or pour or names_no'),
'M8 far gap of a pair not corrected':('layout_checks.py','b = max(b - beyond, 0.01)','b = max(b, 0.01)','test_layout_checks.py','silent_pass or pour or names_no'),
'M9 uneven pair takes one end':('layout_checks.py','ends[q + (0,)], ends[q + (1,)] = z * factor(None, a), z * factor(None, b)','ends[q + (0,)] = z * factor(None, a)','test_layout_checks.py','silent_pass or pour or names_no'),
}
for k,(f,a,b,t,sel) in M.items():
    if not any(k.startswith(x+' ') for x in sys.argv[1:]): continue
    D=Path('/tmp/m_'+k.split()[0]); shutil.copytree('/a/wt6',D,dirs_exist_ok=True)
    p=D/'kicad_mcp'/f; s=p.read_text(); assert s.count(a)>=1,(k,s.count(a)); p.write_text(s.replace(a,b))
    r=subprocess.run(['python3','-m','pytest','-q','-x','-p','no:cacheprovider','tests/'+t]+(['-k',sel] if sel else []),cwd=D,capture_output=True,text=True)
    print(k,'CAUGHT' if r.returncode==1 else 'MISSED' if r.returncode==0 else 'RC%d'%r.returncode,[l for l in r.stdout.splitlines() if l.startswith('FAILED') or ' passed' in l or 'failed' in l],flush=True)

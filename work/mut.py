"""Plant one mistake at a time in a copy of the repo; the named test must fail."""
import subprocess,sys,shutil,os
R='/tmp/m'
M=[("symbol_library_table","kicad_mcp/sch_project_more.py",'"name") or [None, None])[1] == name:\n            return s, e','"name") or [None, None])[1].startswith(name):\n            return s, e'),
("footprint_library_table","kicad_mcp/sch_project_more.py",'lambda m: f"(uri {S.q(uri)})", text[s:e], count=1)','lambda m: f"(uri {S.q(uri)})", text[s:e], count=0) and text[s:e]'),
("schematic_fields","kicad_mcp/schematic.py","block = pat.sub(lambda m: m.group(1) + S.q(value), block, count=1)","block = pat.sub(lambda m: m.group(1) + '\"' + value + '\"', block, count=1)"),
("board_fields","kicad_mcp/pcb_more.py","if f.GetName() == name or (low in","if f.GetName().lower() == low or (low in"),
("library_symbol_fields","kicad_mcp/sch_project_more.py","S.parse(block[ps:pe])[1] == field), None)","S.parse(block[ps:pe])[1].startswith(field)), None)"),
("net_colours","kicad_mcp/pcb_more.py",'nc = ns.get("net_colors") or {}\n    if clear','nc = {}\n    if clear'),
("shape_index","kicad_mcp/_copper/pcb/guided/geom.py","        s.alive = False\n        b = self.b\n        for lay in s.layers:","        s.alive = False\n        b = self.b\n        for lay in s.layers[:1]:")]
for t,f,a,b in M:
    shutil.rmtree(R,ignore_errors=True); shutil.copytree('/repo',R,ignore=shutil.ignore_patterns('.git','.venv'))
    s=open(f'{R}/{f}').read(); assert s.count(a)==1,(t,s.count(a)); open(f'{R}/{f}','w').write(s.replace(a,b))
    r=subprocess.run([sys.executable,'-m','pytest','tests/test_store_structures.py','-k',t,'-q','-p','no:cacheprovider','--tb=line','-W','ignore'],cwd=R,capture_output=True,text=True)
    e=[l for l in r.stdout.splitlines() if l.startswith('E ')]
    print('CAUGHT' if r.returncode==1 and 'PropertyFailure' in r.stdout else 'MISSED/OTHER',t,(e or r.stdout.splitlines()[-3:])[0][:330])

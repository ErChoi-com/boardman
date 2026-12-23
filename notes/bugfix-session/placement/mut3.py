import subprocess,re,sys
F='/w/kicad_mcp/fab.py';J='/w/kicad_mcp/data/jlc_rotations.json';o=open(F).read();j=open(J).read()
M=[
('offset not mirrored on bottom','    if fp.IsFlipped():\n        dy = -dy\n',''),
('box along the board axes','    flat.SetOrientationDegrees(0)\n',''),
('y sign of the middle','mm(pos.y + y * math.cos(a) - x * math.sin(a))','mm(pos.y + y * math.cos(a) + x * math.sin(a))'),
('paste-only pads counted','if p.IsOnCopperLayer() and','if'),
('bottom angle not mirrored','(180.0 - rot) % 360 if bottom','(rot) % 360 if bottom'),
('bottom correction subtracted','"rotation": round((base + corr) % 360, 2)','"rotation": round((base + (-corr if bottom else corr)) % 360, 2)'),
('side always Top','"bottom" if bottom else "top"','"top"'),
('excluded from position files placed','if fp.GetAttributes() & pcbnew.FP_EXCLUDE_FROM_POS_FILES else None','if False else None'),
('left out only by BOM reasons','if why := _not_placed(fp):\n            by','if why := _not_bought(fp):\n            by'),
('project rules not copied','(".kicad_pcb", ".kicad_pro", ".kicad_dru")','(".kicad_pcb",)'),
('only first layer compared','in z.GetLayerSet().Seq():','in list(z.GetLayerSet().Seq())[:1]:'),
('fill noise 0.3 mm','FILL_NOISE_MM = 0.01','FILL_NOISE_MM = 0.3'),
('table rotation dropped','corr, source = float(rule.get("rotation", 0))','corr, source = 0.0'),
]
M=[m for m in M if m[0] in ('side always Top','only first layer compared','fill noise 0.3 mm','project rules not copied')]
for n,a,b in M:
    s,k=o,j
    if a=='J': k=j.replace('Vertical",\n   "rotation": 90','Vertical",\n   "rotation": 90, "offset": [2.54, 0.635]');assert k!=j
    elif a: assert a in o,n; s=o.replace(a,b,1)
    open(F,'w').write(s);open(J,'w').write(k)
    r=subprocess.run([sys.executable,'-m','pytest','tests/test_fab_placement.py','-k','every_part_is_at or small_change or teardrops','-p','no:cacheprovider','-q','-x','-n','1'],cwd='/w',capture_output=True,text=True).stdout
    print(f'{n:36s}',r.strip().splitlines()[-1],re.findall(r'^FAILED \S+::(\w+)',r,re.M),flush=True)

import subprocess,re,sys
F='/w/kicad_mcp/fab.py';J='/w/kicad_mcp/data/jlc_rotations.json';o=open(F).read();j=open(J).read()
M=[('baseline',None,None),
('offset not mirrored on bottom','    if fp.IsFlipped():\n        dy = -dy\n',''),
('middle along board axes','a = math.radians(fp.GetOrientationDegrees())\n    xs, ys','a = 0.0\n    xs, ys'),
('offset y sign','round(-y - oy, 4)','round(-y + oy, 4)'),
('NPTH pads counted',' if p.GetAttribute() != pcbnew.PAD_ATTRIB_NPTH]\n    if not pads:\n        return',']\n    if not pads:\n        return'),
('bottom angle not mirrored','(180.0 - rot) % 360 if bottom','(rot) % 360 if bottom'),
('bottom correction subtracted','"rotation": round((base + corr) % 360, 2)','"rotation": round((base + (-corr if bottom else corr)) % 360, 2)'),
('Layer always Top','"bottom" if bottom else "top"','"top"'),
('exclude_from_pos placed','if fp.GetAttributes() & pcbnew.FP_EXCLUDE_FROM_POS_FILES else None','if False else None'),
('SolderJumper bought','|SolderJumper|','|'),
('.kicad_dru not copied','(".kicad_pcb", ".kicad_pro", ".kicad_dru")','(".kicad_pcb", ".kicad_pro")'),
('only the first layer compared','in z.GetLayerSet().CuStack():','in list(z.GetLayerSet().CuStack())[:1]:'),
('only the first zone compared','for key, z in zones.items():','for key, z in list(zones.items())[:1]:'),
('noise 0.01 -> 0.3','FILL_NOISE_MM = 0.01','FILL_NOISE_MM = 0.3'),
('left_out only from BOM reasons','if why := _not_placed(fp):\n            by','if why := _not_bought(fp):\n            by'),
('faces left/right swapped','("right", "top right", "top", "top left", "left", "bottom left", "bottom", "bottom right")','("left", "top left", "top", "top right", "right", "bottom right", "bottom", "bottom left")'),
('table offset back (json)','J',None)]
for n,a,b in M:
    s,k=o,j
    if a=='J': k=j.replace('Vertical",\n   "rotation": 90','Vertical",\n   "rotation": 90, "offset": [2.54, 0.635]');assert k!=j
    elif a: assert a in o,n; s=o.replace(a,b,1)
    open(F,'w').write(s);open(J,'w').write(k)
    r=subprocess.run([sys.executable,'-m','pytest','tests/test_fab_placement.py','-p','no:cacheprovider','-q','-n','2'],cwd='/w',capture_output=True,text=True).stdout
    print(f'{n:36s}',r.strip().splitlines()[-1],re.findall(r'^FAILED \S+::(\w+)',r,re.M),flush=True)

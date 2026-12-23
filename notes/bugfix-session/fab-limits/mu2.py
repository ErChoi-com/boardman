import subprocess,sys,re
A='/w/kicad_mcp/fab.py';B='/w/kicad_mcp/rules.py';o={A:open(A).read(),B:open(B).read()}
M=[('unchanged',A,'',''),
('4L hole to hole of parts dropped',B,'part_hole_to_inner_mm=0.3, part_hole_to_hole_mm=0.45','part_hole_to_inner_mm=0.3'),
('2oz SMD gap back to .15',B,'smd_pad_gap_mm=0.16','smd_pad_gap_mm=0.15'),
('lightest layer decides the weight',B,'oz = st["copper_layers"], max(','oz = st["copper_layers"], min('),
('4L 2oz ring .15 smd gap dropped',B,'min_track_width_mm=0.15, smd_pad_gap_mm=0.15','min_track_width_mm=0.15'),
('marked thermal vias not vias',A,"if pad.GetProperty() == pcbnew.PAD_PROP_HEATSINK or min(","if min("),
('footprint clearance kept',A,"            fp.SetLocalClearance(None)      #","            pass      #"),
('ring slack gone',A,'return round(limit - 0.0005, 6) if key == "part_ring_mm" else limit','return limit'),
('arcs left out',A," || B.Type == 'Arc')",")"),
('4L hole to hole .2->.05',B,'min_hole_to_hole_mm=0.2, min','min_hole_to_hole_mm=0.05, min'),
('4L edge .2->.05',B,'min_copper_edge_clearance_mm=0.2, part','min_copper_edge_clearance_mm=0.05, part'),
('4L via hole to track .2->.1',B,'min_via_annular_width_mm=0.05, min_hole_clearance_mm=0.2','min_via_annular_width_mm=0.05, min_hole_clearance_mm=0.1'),
('severities kept',A,'for k in ("rule_severities", "drc_exclusions")','for k in ()')]
M=[x for x in M if x[0].startswith(('unchanged', '4L hole to hole of parts', '2oz SMD gap', 'lightest layer', 'ring slack gone', 'arcs left out', '4L hole to hole .2', '4L edge', '4L via hole', 'footprint clearance'))]
for n,f,a,b in M:
    for p,t in o.items(): open(p,'w').write(t)
    if a: assert a in o[f],n; open(f,'w').write(o[f].replace(a,b,1))
    r=subprocess.run([sys.executable,'-m','pytest','tests/test_fab_limits.py','-k','not lowering and not raising and not within and not smallest','-p','no:cacheprovider','-q','-n','1'],cwd='/w',capture_output=True,text=True).stdout
    print(f'{n:40s}',r.strip().splitlines()[-1],re.findall(r'^FAILED \S+::(\w+)',r,re.M),flush=True)

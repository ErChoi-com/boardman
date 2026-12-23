import subprocess,shutil,sys,time
from pathlib import Path
K='kicad_mcp/'
C,LF,LC,B,CV,SI,HS,CM=(K+x+'.py' for x in ('calculators','line_field','layout_checks','bus_checks','check_voltages','simulate','highspeed','calculators_more'))
LAY=['tests/test_layout_checks.py']
NUM=['tests/test_calculators.py','tests/test_line_field.py']
tc='tests/test_calculators.py tests/test_line_field.py tests/test_validation_bugs.py tests/test_pcb_models_stackup.py tests/test_layout_checks.py'.split()
tb=['tests/test_bus_checks.py','tests/test_validation_bugs.py','-k','cc_fault or type_c or usb_c_rd or data_lines or side_of']
tv=['tests/test_check_voltages.py','tests/test_validation_bugs.py','tests/test_spice_names.py','tests/test_stress.py','-k','check_voltages or test_a_net or spice_names or fuse or ferrite or dnp or zener or populate']
M=[('er mean by thickness, not in series',C,"return sum(h for h, _ in sheets) / sum(h / er for h, er in sheets)","return sum(h * er for h, er in sheets) / sum(h for h, _ in sheets)",tc),
('inner layer er weighted by height, not 1/height',C,"(e1 / h1 + e2 / h2) / (1 / h1 + 1 / h2)","(e1 * h1 + e2 * h2) / (h1 + h2)",tc),
('inner-layer IPC limit 17.5 A -> 35 A',C,"0.024: 17.5","0.024: 35.0",['tests/test_calculators.py','tests/test_validation_numbers.py','tests/test_validation_bugs.py','-k','test_calculators or trace or via or ipc']),
('via: out_of_range never said',C,"if (why := ipc2221_outside(Imax, temp_rise_c)) else {}","if (why := None) else {}",['tests/test_calculators.py','tests/test_validation_numbers.py','tests/test_validation_bugs.py','-k','test_calculators or trace or via or ipc']),
('assumed copper thickness not said',C,'if s["type"] == "dielectric" or s is stack[idx]:','if s["type"] == "dielectric":',['tests/test_pcb_models_stackup.py','tests/test_calculators.py','-k','test_calculators or figures or sheet or stackup']),
('track thickness under 10% of w or h ignored',LF,"if t < 1e-3 * min(w, h):","if t < 1e-1 * min(w, h):",NUM+LAY),
('pair uncoupled beyond 0.5 h instead of 5 h',LC,'gap > 5 * g["height_mm"]','gap > 0.5 * g["height_mm"]',LAY+['tests/test_validation_bugs.py','-k','layout or impedance']),
('5 mm without a plane let pass',LC,"PLANE_GAP_MM = 0.5","PLANE_GAP_MM = 5.0",LAY+['tests/test_validation_bugs.py','-k','layout or impedance']),
('3 mm round a hole excused',LC,"PLANE_HOLE_MM = 0.5","PLANE_HOLE_MM = 3.0",LAY+['tests/test_validation_bugs.py','-k','layout or impedance']),
('CC: a DNP Rd counts',B,"downs = [r for r, o in b.on(net, \"R\") if b.ground(o) and _fitted(b, r)]","downs = [r for r, o in b.on(net, \"R\") if b.ground(o)]",tb),
('a DNP part reaches a net',B,"if r != conn and _fitted(b, r)\n","if r != conn\n",tb),
('CC tied straight to a supply not failed',B,"if net and b.rail(net) is not None:\n            findings","if False:\n            findings",tb),
('CC with only a TVS taken for a chip',B,"and r not in ups and not _is_protection(b.parts.get(r, {}))]","and r not in ups]",tb),
('hub ports failed as swapped',B,"if got is None or got != side and len(own) > 2:","if got is None:",tb),
('DNP parts without a model block their nets',CV,"""and not ref.startswith("#")
                  and not info.get("dnp")""","""and not ref.startswith("#")
                  """,tv),
('ferrite by reference FB not closed',CV,'or bool(re.match(r"FB\\d", ref))','',tv),
('MOSFET with no .model: 3 nodes read as 4',CV,"return 4 if len(words) > 5 else 3","return 4 if len(words) > 4 else 3",tv),
('zener simulated as a plain diode when its lib says so',CV,'if ST._is_zener(info) or "zener" in text:','if False:',tv),
('capacitor/inductor in kilo or mega accepted',SI,'if prefix in ("k", "M", "G", "T"):','if prefix in ("G", "T"):',['tests/test_part_values.py','tests/test_kicad_value.py']),
('net_lengths: pair under 50 mm coupled reported uncoupled',HS,'stats["coupled_mm"][0] <= 0.5','stats["coupled_mm"][0] <= 5',['tests/test_highspeed.py','tests/test_validation_bugs.py']),
]
import itertools
out=open('/a/scripts/mut.out','a')
for name,f,a,b,ts in M[int(sys.argv[1]):int(sys.argv[2])]:
    MD='/tmp/m'+sys.argv[1]; shutil.rmtree(MD,True); shutil.copytree('/a/wt',MD,symlinks=True)
    p=Path(MD)/f; t=p.read_text(encoding='utf-8')
    if t.count(a)!=1: print('BADMUT',name,t.count(a),file=out,flush=True); continue
    p.write_text(t.replace(a,b),encoding='utf-8'); s=time.time()
    ds=['--deselect=tests/test_validation_bugs.py::'+x for x in ('test_lmr16006_output_uses_the_datasheet_reference','test_swapped_i2c_lines_are_noticed','test_placement_is_the_part_centre_at_any_angle','test_an_open_supply_pin_is_noticed','test_a_part_left_out_of_the_order_is_named','test_an_order_needs_the_board_to_match_the_schematic','test_an_led_with_no_resistor_does_not_pass')]
    r=subprocess.run([sys.executable,'-m','pytest','-q','-x','-p','no:cacheprovider',*ds,*ts],cwd=MD,capture_output=True,text=True)
    last=[l for l in r.stdout.splitlines() if l.startswith(('FAILED','ERROR'))]
    print('CAUGHT' if r.returncode==1 else 'MISSED' if r.returncode==0 else 'RC%d'%r.returncode,'|',name,'|',last[:1],r.stdout.splitlines()[-1:],'%.0fs'%(time.time()-s),file=out,flush=True)

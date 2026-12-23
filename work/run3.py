import subprocess,sys,pathlib,concurrent.futures as cf,threading,time
S=pathlib.Path('/tmp/claude-0/s/507577342354/scratchpad'); T=S/'trial2'; out=S/'full1'; out.mkdir(exist_ok=True)
skip={'test_board_e2e','test_check_voltages','test_stress','test_stress_dc_currents','test_bus_checks','test_layout_checks','test_cosim_gamepad','test_firmware','test_firmware_inputs','test_run_firmware','test_renode_i2c_address','test_fw_props'}
files=[f for f in sorted(T.glob('tests/test_*.py'),key=lambda p:-p.stat().st_size) if f.stem not in skip]
def run(f):
    t=time.time()
    cmd="mkdir -p /tmp/h/.config/kicad/10.0; cp /usr/share/kicad/template/fp-lib-table /usr/share/kicad/template/sym-lib-table /tmp/h/.config/kicad/10.0/; P=$(python3 -c 'import sysconfig;print(sysconfig.get_path(\"platlib\"))'); mkdir -p $P; echo /py > $P/py.pth; cp -r /repo /tmp/r; cd /tmp/r; python3 -m pytest -p no:cacheprovider -q -rfE tests/%s"%f.name
    r=subprocess.run(['docker','run','--rm','--init','--label','full1','-u','root','--cpus','1','-v',f'{T}:/repo:ro','-v',f'{S}/py313:/py:ro','-e','HOME=/tmp/h','-e','PYTHONDONTWRITEBYTECODE=1','kicad/kicad:10.0','sh','-c',cmd],capture_output=True,text=True)
    (out/(f.stem+'.log')).write_text(r.stdout+r.stderr)
    last=[l for l in r.stdout.splitlines() if l.strip()][-1:] 
    print(f.stem,r.returncode,round(time.time()-t),last,flush=True)
with cf.ThreadPoolExecutor(2) as ex: list(ex.map(run,files))
print('DONE',flush=True)

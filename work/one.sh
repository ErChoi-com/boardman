mkdir -p /tmp/h/.config/kicad/10.0; cp /usr/share/kicad/template/*-lib-table /tmp/h/.config/kicad/10.0/; P=$(python3 -c 'import sysconfig;print(sysconfig.get_path("platlib"))'); mkdir -p $P; echo /py > $P/py.pth; cp -r /repo /tmp/r; cd /tmp/r
if [ -n "$OLD" ]; then python3 - <<'P'
p='kicad_mcp/firmware.py'; t=open(p).read()
t=t.replace("    _clear_results(out)\n",'    for f in [*out.glob("*.txt"), out / "usb.json"]:\n        f.unlink(missing_ok=True)\n'); open(p,'w').write(t)
P
fi
python3 -m pytest -p no:cacheprovider -q tests/test_run_firmware.py -k "only_its_own" 2>&1 | grep -E "^E  |passed|failed" | cut -c1-250

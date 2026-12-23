mkdir -p /tmp/h/.config/kicad/10.0; cp /usr/share/kicad/template/*-lib-table /tmp/h/.config/kicad/10.0/
P=$(python3 -c 'import sysconfig;print(sysconfig.get_path("platlib"))'); mkdir -p $P; echo /py > $P/py.pth
cp -r /repo /tmp/r; cd /tmp/r

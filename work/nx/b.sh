mkdir -p /tmp/h/.config/kicad/10.0; cp /usr/share/kicad/template/*-lib-table /tmp/h/.config/kicad/10.0/
P=$(python3 -c 'import sysconfig;print(sysconfig.get_path("platlib"))'); mkdir -p $P; echo /py > $P/py.pth; echo /tmp/r >> $P/py.pth
cp -r /repo /tmp/r; cd /tmp/r/examples/NodeX-F407; python3 build.py > /o/build.log 2>&1; echo build $?; tail -4 /o/build.log
cd NodeX-F407; kicad-cli sch erc --format json -o /o/new.erc.json NodeX-F407.kicad_sch | tail -2; grep -oE '"type": "[a-z_]*"' /o/new.erc.json | sort | uniq -c
kicad-cli sch export netlist -o /o/new.net NodeX-F407.kicad_sch | tail -1; grep -cE '\(net' /o/new.net

#!/bin/sh
S=/tmp/claude-0/s/507577342354/scratchpad
timeout "$1" docker run --init --rm --name audittt-$$ --cpus 1 -u root -v ${REPO:-$S/audit_tt}:/repo:ro -v $S/py313:/py:ro -v $S/audit_w:/w -e HOME=/tmp/h -e PYTHONDONTWRITEBYTECODE=1 -w /tmp kicad/kicad:10.0 sh -c 'mkdir -p /tmp/h/.config/kicad/10.0; cp /usr/share/kicad/template/*-lib-table /tmp/h/.config/kicad/10.0/; P=$(python3 -c "import sysconfig;print(sysconfig.get_path(\"platlib\"))"); mkdir -p $P; echo /py > $P/py.pth; '"$2" 2>&1

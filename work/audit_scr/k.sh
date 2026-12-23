#!/bin/bash
# k.sh <repo dir> <cmd...>   repo is copied inside (rw) so mount stays untouched
S=/tmp/claude-0/s/507577342354/scratchpad; R=$1; shift
timeout 580 docker run --rm --name aud-$$ -u root -v $R:/ro:ro -v $S/py313:/py:ro -v $S/audit_scr:/scr:ro -e HOME=/tmp/h -e PYTHONDONTWRITEBYTECODE=1 -w /tmp kicad/kicad:10.0 sh -c 'mkdir -p /tmp/h /repo; cp -r /ro/kicad_mcp /ro/tests /repo/; cp /ro/*.* /repo/ 2>/dev/null; P=$(python3 -c "import sysconfig;print(sysconfig.get_path(\"platlib\"))"); mkdir -p $P; echo /py > $P/py.pth; '"$*" 2>&1

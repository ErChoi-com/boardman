#!/bin/bash
# k.sh <repo> <cmd>; DARGS = extra docker args
S=/tmp/claude-0/s/507577342354/scratchpad; R=$1; shift
timeout 590 docker run --rm --cpus 1.5 --name aud2-$$ -u root $DARGS -v $R:/ro:ro -v $S/py313:/py:ro -v $S/storage/audit2_s:/scr:ro -e HOME=/tmp/h -e PYTHONDONTWRITEBYTECODE=1 -w /tmp kicad/kicad:10.0 sh -c 'mkdir -p /tmp/h /repo; cp -r /ro/. /repo/; P=$(python3 -c "import sysconfig;print(sysconfig.get_path(\"platlib\"))"); mkdir -p $P; echo /py > $P/py.pth; '"$*" 2>&1

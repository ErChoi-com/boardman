#!/bin/sh
# d.sh <repo dir> <shell command>: run in the KiCad image with that checkout mounted read-only at /repo
R=$1; shift
exec timeout ${T:-580} docker run --rm --init --cpus 1 $DARGS -e TESTS -u root -v $R:/repo:ro -v /tmp/claude-0/s/507577342354/scratchpad/py313:/py:ro -v /tmp/claude-0/s/507577342354/scratchpad/storage:/st:ro -e HOME=/tmp/h -e PYTHONDONTWRITEBYTECODE=1 -w /repo kicad/kicad:10.0 sh -c 'mkdir -p /tmp/h; P=$(python3 -c "import sysconfig;print(sysconfig.get_path(\"platlib\"))"); mkdir -p $P; echo /py > $P/py.pth; '"$*" 2>&1

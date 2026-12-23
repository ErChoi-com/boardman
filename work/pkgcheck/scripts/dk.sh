#!/bin/sh
# dk.sh NAME TIMEOUT 'command' : one container, my libs by .pth, /w = my work folder
P=/tmp/claude-0/s/507577342354/scratchpad
R=/home/user/tracewright/.claude/worktrees/agent-abddfb0107ba6aced
timeout $2 docker run --rm --name pkgcheck-$1 -u root -v $R:/repo:ro -v $P/py313:/py:ro -v $P/pkgcheck/lib:/gl:ro -v $P/pkgcheck/work:/w -v $P/pkgcheck/scripts:/s:ro -e HOME=/tmp/h -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONUNBUFFERED=1 -w /tmp kicad/kicad:10.0 sh -c 'mkdir -p /tmp/h; P=$(python3 -c "import sysconfig;print(sysconfig.get_path(\"platlib\"))"); mkdir -p $P; printf "/py\n/gl\n" > $P/py.pth; '"$3" 2>&1

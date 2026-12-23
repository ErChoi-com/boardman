#!/bin/sh
P=/tmp/claude-0/s/507577342354/scratchpad/pkgcheck
export TMPDIR=$P/tmp PYTHONPATH=$P/lib KICAD_CLI=$P/scripts/kcli PYTHONDONTWRITEBYTECODE=1 CHECK_PACKAGE_DEBUG=1
exec python3 /home/user/tracewright/.claude/worktrees/agent-abddfb0107ba6aced/tests/outside/faults.py "$@"

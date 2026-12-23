P=/tmp/claude-0/s/507577342354/scratchpad/partner
docker rm -f partner-mcp >/dev/null 2>&1; rm -f $P/io/ready
docker run -d --name partner-mcp -u root -v /home/user/tracewright/.claude/worktrees/agent-a50a4d9e566047bc8:/repo:ro -v /tmp/claude-0/s/507577342354/scratchpad/py313:/py:ro -v $P/work:/work -v $P/io:/io -v $P/bin:/pbin:ro -e HOME=/tmp/h -e PYTHONDONTWRITEBYTECODE=1 $EXTRA -w /work kicad/kicad:10.0 sh -c 'mkdir -p /tmp/h/.config/kicad/10.0; cp /usr/share/kicad/template/*-lib-table /tmp/h/.config/kicad/10.0/; S=$(python3 -c "import sysconfig;print(sysconfig.get_path(\"platlib\"))"); mkdir -p $S; echo /py > $S/py.pth; python3 /pbin/daemon.py > /io/daemon.log 2>&1'
for i in $(seq 60); do [ -f $P/io/ready ] && break; sleep 1; done; ls $P/io

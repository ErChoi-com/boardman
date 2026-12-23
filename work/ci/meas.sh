#!/bin/sh
# meas.sh TREE NAME 'command': in the KiCad container, with Renode and ARM GCC
tree=$1 name=$2; shift 2
exec docker run --init --rm --name tt-$name --cpus ${CPUS:-1.5} -u root -v $tree:/repo -v /tmp/claude-0/s/507577342354/scratchpad/ci/trees:/trees -v /tmp/claude-0/s/507577342354/scratchpad/py313:/py:ro -v /tmp/claude-0/s/507577342354/scratchpad/ci:/ci -v /tmp/claude-0/s/507577342354/scratchpad/testtools/renode/renode_1.17.1-portable:/renode:ro \
 -e HOME=/tmp/h -e PYTHONDONTWRITEBYTECODE=1 -e MEASURE_OUT=/ci/m/$name.jsonl -e RENODE=/renode/renode -w /repo kicad/kicad:10.0 sh -c 'mkdir -p /tmp/h/.config/kicad/10.0; cp /usr/share/kicad/template/*-lib-table /tmp/h/.config/kicad/10.0/; P=$(python3 -c "import sysconfig;print(sysconfig.get_path(\"platlib\"))"); mkdir -p $P; printf "/py\n/ci/plug\n" > $P/py.pth; export PATH=$PATH:/ci/armbin; '"$*"

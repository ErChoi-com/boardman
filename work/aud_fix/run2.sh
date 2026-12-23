#!/bin/bash
# run.sh name cmd
A=/tmp/claude-0/s/507577342354/scratchpad/aud_fix
docker run --rm -u root --name $1 -v $A/new:/new:ro -v $A/old:/old:ro -v $A/fix:/fix:ro -v $A/main:/main:ro -v /tmp/claude-0/s/507577342354/scratchpad/py313:/py:ro -v $A/o:/o -e PYTHONDONTWRITEBYTECODE=1 -e HOME=/tmp/h -e KICAD_BIN=/usr/bin -e APPDATA=/tmp/h/.config kicad/kicad:10.0 bash -c "source /o/setup.sh; cd /o; $2" 2>&1 | grep -vi "swig\|importlib"

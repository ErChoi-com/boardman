#!/bin/sh
# hostfw.sh TREE [-k word]: test_fw_props on this PC (it has gcc), kicad-cli from the container
S=/tmp/claude-0/s/507577342354/scratchpad/testtools
KICAD_BIN=$S/bin TMPDIR=$S/tmp timeout 400 python3 $S/host.py "$@" 2>&1

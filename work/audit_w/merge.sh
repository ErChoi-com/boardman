#!/bin/sh
W=/tmp/claude-0/s/507577342354/scratchpad/audit_w; S=$W/..
r() { echo "##### $1"; REPO=$S/audit_m_$1 $W/run.sh 1500 "cd /tmp; for t in $2; do echo \"-- \$t\"; python3 /repo/tests/run_tests.py \$t | grep -vE '^PASS'; done"; }
r cpu-and-usb "quality_xref test_families registration test_bench board_arrange"
r storage-layer "board_arrange test_families registration project_open stateful_board isolation hierarchy"
r combined "test_bus_checks test_check_voltages test_sch_power test_sch_router test_design_check quality_xref test_calculators test_families registration test_sexpr hierarchy modelgen_tools"

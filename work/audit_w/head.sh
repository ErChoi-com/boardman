#!/bin/sh
W=/tmp/claude-0/s/507577342354/scratchpad/audit_w
REPO=$W/../audit_m_head $W/run.sh 3000 "cd /tmp; for t in quality_xref quality_weak test_bus_checks test_calculators test_check_voltages test_design_check test_families registration test_sch_power test_sch_router test_exports checkpoints test_board_arrange project_open; do echo \"-- \$t\"; python3 /repo/tests/run_tests.py \$t | grep -vE '^PASS'; done"

cd /tmp/claude-0/s/507577342354/scratchpad/audit_w
REPO=/tmp/claude-0/s/507577342354/scratchpad/audit_m_pc ./runpc.sh 1500 'python3 -m pytest /repo/tests/outside -p no:cacheprovider -q -rfEs -k "planted or lone"' > last1.log
REPO=/tmp/claude-0/s/507577342354/scratchpad/audit_m_head ./run.sh 1500 'cd /tmp; for t in test_check_voltages test_design_check test_families registration test_sch_power project_open test_board_arrange; do echo "-- $t"; python3 /repo/tests/run_tests.py $t | grep -vE "^PASS"; done' > last2.log
echo done >> last2.log

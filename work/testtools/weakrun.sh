cd /tmp
t() { timeout 900 python3 /repo/tests/run_tests.py "$@" | grep -v "^$"; }
t test_stateful_board
t test_sch_project_more -k validate_and_planted
t test_sch_project_more -k netclass
t test_pcb_more -k ratsnest_agrees
t test_sch_graphics_variants -k bulk
t test_simulate -k ngspice_found
t test_firmware -k table
t test_registration

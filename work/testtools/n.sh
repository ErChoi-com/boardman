R="python3 -u /repo/tests/run_tests.py"
$R test_board_arrange; $R test_hierarchy -k removing; $R test_sch_power; $R test_sch_router -k passes; $R quality_xref -k known

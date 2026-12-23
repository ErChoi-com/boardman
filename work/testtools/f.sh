R="python3 -u /repo/tests/run_tests.py"
$R test_design_check -k by_hand; $R test_design_check -k two_top; $R test_check_voltages; $R test_calculators; $R test_bus_checks; $R test_sexpr; $R quality_; $R registration; $R test_modelgen_tools

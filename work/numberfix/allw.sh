N=/tmp/claude-0/s/507577342354/scratchpad/numberfix
$N/ts.sh x1 tests/test_validation_bugs.py tests/test_design_check.py tests/test_bus_checks.py tests/test_check_voltages.py tests/test_check_board.py tests/test_intent_keys.py tests/test_validation_faults.py tests/test_validation_numbers.py tests/test_circuit_props.py tests/test_part_values.py
$N/ts.sh x2 tests/test_board_e2e.py -k "test_0 and not 09 and not 08"
docker exec -w /repo numberfix-kicad python3 /n/s/sums.py sense gamepad nodex > $N/x3.log 2>&1
$N/ts.sh x4 tests/test_stress.py tests/test_analog_check.py tests/test_netlist_design.py
echo done > $N/x.done

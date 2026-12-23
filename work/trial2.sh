mkdir -p /tmp/h; P=$(python3 -c "import sysconfig;print(sysconfig.get_path('platlib'))"); mkdir -p $P; echo /py > $P/py.pth; echo /repo >> $P/py.pth
f() { grep -E "^(FAILED|ERROR)|passed|failed|^E  " | cut -c1-400 | tail -40; }
python3 -m pytest -q -p no:cacheprovider tests/test_check_board.py 2>&1 | f
python3 -m pytest -q -p no:cacheprovider tests/test_design_check.py tests/test_bus_checks.py tests/test_check_voltages.py tests/test_stress.py tests/test_tool_schemas.py tests/test_fab_freshness.py tests/test_order_matches_schematic.py 2>&1 | f

python3 -u /repo/tests/run_tests.py test_design_check -k filter
timeout 520 python3 -u /out/mutrun.py /repo/kicad_mcp/design_check.py test_design_check --lines 91-133,427,598

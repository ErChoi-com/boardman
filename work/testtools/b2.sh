timeout 1500 python3 -u /out/mutrun.py /repo/kicad_mcp/check_voltages.py test_check_voltages --lines 46-75,333-412 > /out/mut_check_voltages.txt 2>&1
timeout 2400 python3 -u /out/mutrun.py /repo/kicad_mcp/design_check.py test_design_check --lines 82-133,400-470,534-600 > /out/mut_design_check.txt 2>&1

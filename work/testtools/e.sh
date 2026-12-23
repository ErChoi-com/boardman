timeout 1200 python3 -u /out/mutrun.py /repo/kicad_mcp/check_voltages.py test_check_voltages --lines 367-378,385,410 > /out/mut_cv_after.txt 2>&1
timeout 900 python3 -u /out/mutrun.py /repo/kicad_mcp/calculators_more.py test_calculators_more --lines 116,125-126,344-380,422 > /out/mut_cm_after.txt 2>&1

while pgrep -f nothing_here >/dev/null; do sleep 1; done
python3 -u /out/mutrun.py /repo/kicad_mcp/bus_checks.py test_bus_checks --lines 38-39,57,59,199 > /out/mut_bus_after.txt 2>&1
python3 -u /out/mutrun.py /repo/kicad_mcp/calculators_more.py test_calculators_more --lines 71-150,327-380,389-424,465-490 > /out/mut_calculators_more.txt 2>&1

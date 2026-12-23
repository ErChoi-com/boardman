timeout 3300 python3 -u /out/mutrun.py /repo/kicad_mcp/sch_power.py test_sch_power --lines 97-180
echo == router
timeout 3300 python3 -u /out/mutrun.py /repo/kicad_mcp/sch_router.py test_sch_router --lines 516-581,852-861 --max 40

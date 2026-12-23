for t in sch_power board_arrange project_open quality_ families registration tool_ isolation fw_props; do echo "== $t"; python3 -u /repo/tests/run_tests.py $t; done
python3 -u /out/mutrun.py /repo/kicad_mcp/sch_power.py test_sch_power --lines 124,174

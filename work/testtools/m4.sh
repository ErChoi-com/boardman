python3 -u /out/mutrun.py /repo/kicad_mcp/board.py test_board_arrange --lines 205-223
python3 -u /out/mutrun.py /repo/kicad_mcp/hierarchy.py test_hierarchy --lines 342-364
timeout 900 python3 -u /out/mutrun.py /repo/kicad_mcp/sch_power.py test_sch_power --lines 100-189
python3 -u /out/mutrun.py /repo/kicad_mcp/families.py test_families --lines 1-34

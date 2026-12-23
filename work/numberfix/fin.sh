N=/tmp/claude-0/s/507577342354/scratchpad/numberfix; rm -f $N/fin.done
( $N/t.sh 1 now g1 tests/test_sch_connectivity.py tests/test_sch_project_more.py tests/test_sch_nets.py tests/test_sch_graphics_variants.py tests/test_sch_units_buses.py tests/test_hierarchy.py tests/test_explore_sch.py tests/test_sch_tidy.py tests/test_tool_schemas.py tests/test_lint.py
  docker exec -w /tmp numberfix-kicad python3 /n/s/conn.py /n/snap/g1 > $N/conn_new.log 2>&1
  docker exec -w /tmp numberfix-kicad python3 /n/s/conn.py /n/fzb > $N/conn_old.log 2>&1 ) &
( $N/t.sh 2 now g2 tests/test_fab_freshness.py tests/test_fab_placement.py tests/test_fab_silk_labels.py tests/test_order_matches_schematic.py tests/test_design_check.py tests/test_stateful_board.py
  $N/t.sh 2 now g3 tests/test_check_voltages.py -k "open or suppl or jumper or no_connect"
  $N/t.sh 2 now g4 tests/test_sch_autoplace.py tests/test_sch_router.py tests/test_sch_route_quality.py tests/test_sch_neat.py
  $N/t.sh 2 now g5 tests/test_board_e2e.py -k "test_0 and not 08 and not 09" ) &
wait; touch $N/fin.done

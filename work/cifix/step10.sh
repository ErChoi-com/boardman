fails=0
for s in tests/*_test.py; do
  [ "$s" = tests/TEMPLATE_test.py ] && continue
  echo "::group::$s"
  if "$PY" "$s"; then echo "PASS $s"; else echo "FAIL $s"; fails=$((fails + 1)); fi
  echo "::endgroup::"
done
[ "$fails" -eq 0 ]

"$PY" -m pytest tests/test_*.py -p no:cacheprovider -q -rfE --timeout=900 \
  -W error::ResourceWarning --continue-on-collection-errors

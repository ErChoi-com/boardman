cd /repo; python3 -m pytest -p no:cacheprovider tests/outside -q --tb=short -k "planted or lone or cannot_be or without_a_schematic or command_line" 2>&1 | grep -v arn | tail -30

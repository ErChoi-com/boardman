import sys; from unittest.mock import MagicMock
for m in ('wx','pcbnew'): sys.modules[m]=MagicMock()
sys.path[:0]=[sys.argv[1],'/tmp/claude-0/s/507577342354/scratchpad/py313',sys.argv[1]+'/tests']; sys.dont_write_bytecode=True
import runpy; sys.argv=['run_tests.py','test_fw_props',*sys.argv[2:]]; runpy.run_path(sys.path[0]+'/tests/run_tests.py',run_name='__main__')

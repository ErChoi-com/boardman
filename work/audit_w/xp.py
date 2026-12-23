import sys; W='/tmp/claude-0/s/507577342354/scratchpad/audit_tt'; sys.path[:0]=[W+'/tests',W]
import tempfile; from pathlib import Path
import test_quality_xref as T
d=Path(tempfile.mkdtemp(dir='.')).resolve()
for i,(s) in enumerate([
 "from kicad_mcp import board as B\ndef test_a(monkeypatch): monkeypatch.setattr(B, 'add_via', lambda *a: 1)",
 "from kicad_mcp import board as B\nfrom unittest import mock\ndef test_a():\n    with mock.patch.object(B, 'add_via'): pass",
 "from kicad_mcp import board as B\ndef test_a(): print(B.add_via)",
 "from kicad_mcp import board as B\ndef test_a(): assert B.add_via",
 "from kicad_mcp import board as B\ndef test_a(): x = [B.add_via]",
 "import unittest\nfrom kicad_mcp import board as B\ndef test_a():\n    raise unittest.SkipTest('x')\n    B.add_via(1,2)",
 "import pytest\nfrom kicad_mcp import board as B\ndef test_a():\n    with pytest.raises(TypeError): B.add_via()",
 "from kicad_mcp import board as B\ndef test_a():\n    if False: B.add_via(1,2)",
 "from kicad_mcp import board as B\nOLD = B.add_via\ndef test_a(): pass",
]): print(T._covered(T._plant(d/str(i),s)), '|', s.replace('\n','; '))

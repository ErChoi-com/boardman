import sys; sys.path.insert(0,'tests')
import test_layout_checks as T, tempfile, pathlib
from kicad_mcp import layout_checks as L, explore_pcb as X
w=pathlib.Path(tempfile.mkdtemp()); p=T._over_ground(w,'a',2.9,.5)
print(X.Board(p).segs); print(L.check_impedance(p,{"SIG":50},10))

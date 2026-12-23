import sys; sys.path.insert(0,'/repo/tests'); sys.path.insert(0,'/repo')
import _validation as V, tempfile, pathlib
from kicad_mcp import check_voltages as M
for a,b in (("A","B"),("PA","PB")):
    sch=V.schematic(pathlib.Path(tempfile.mkdtemp())/"x", {"J1": V.HEADER2, "J2": V.HEADER2, "R1": "1k", "R2": "1k", "C1": "100n 10V"},
                 {a: ["J1.1", "R1.1"], b: ["J2.1", "R2.1"], "M": ["R1.2", "R2.2", "C1.1"], "GND": ["J1.2", "J2.2", "C1.2"]})
    print(M.check_voltages(sch, expect={a:[0,12],b:[0,12]}))

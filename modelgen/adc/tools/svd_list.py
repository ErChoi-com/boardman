"""svd_list.py <svd file> <peripheral>: every register of the block with its offset, reset value and fields
(name[first bit:width], access). Read-only; run with python3 -I."""
import sys
import xml.etree.ElementTree as ET

svd, name = sys.argv[1], sys.argv[2]
root = ET.parse(svd).getroot()
P = {p.findtext("name"): p for p in root.iter("peripheral")}
p = P[name]
if p.get("derivedFrom"):
    p = P[p.get("derivedFrom")]
for r in p.iter("register"):
    fs = []
    for f in r.iter("field"):
        lo = f.findtext("bitOffset")
        w = f.findtext("bitWidth") or "1"
        acc = f.findtext("access") or ""
        fs.append(f"{f.findtext('name')}[{lo}{'' if w == '1' else ':' + w}]{'' if not acc else '(' + acc + ')'}")
    print(f"{r.findtext('addressOffset'):>6} {r.findtext('name'):12} reset={r.findtext('resetValue')} {' '.join(fs)}")

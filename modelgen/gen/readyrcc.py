"""Arguments of our TracewrightReadyRcc (kicad_mcp/data/renode) for an SVD block that no Renode class fits:
from the SVD's field names, the ready flags a clock setup waits on. A field X..ON with a field X..RDY in the
same register (CR.HSION, CR.HSIRDY): the ready flag follows the enable bit. Fields SW and SWS in one register
of one width (CFGR.SW, CFGR.SWS): the status follows the switch. Only a block with at least one such pair
gets the class; the rest of its registers hold what firmware writes, from the SVD's reset values."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from functools import lru_cache

CLASS = "Miscellaneous.TracewrightReadyRcc"
FILE = "TracewrightReadyRcc.cs"


def _int(s, default=None):
    s = (s or "").strip()
    if not s:
        return default
    s = s.lower().replace("#", "0x") if s.startswith("#") else s
    return int(s, 0)


@lru_cache(maxsize=None)
def _peripherals(svd_path):
    root = ET.parse(svd_path).getroot()
    return root, {p.findtext("name"): p for p in root.iter("peripheral")}


def _fields(r):
    out = {}
    for f in r.iter("field"):
        if f.findtext("bitOffset") is not None:
            lo, w = _int(f.findtext("bitOffset")), _int(f.findtext("bitWidth"), 1)
        elif f.findtext("bitRange"):
            hi, lo = map(int, re.findall(r"\d+", f.findtext("bitRange")))
            w = hi - lo + 1
        elif f.findtext("lsb") is not None:
            lo = _int(f.findtext("lsb"))
            w = _int(f.findtext("msb")) - lo + 1
        else:
            continue
        out[f.findtext("name")] = (lo, w)
    return out


def args(svd_path, name):
    """Constructor arguments for SVD peripheral name, or None when its fields show no ready flag to follow."""
    root, ps = _peripherals(str(svd_path))
    p = ps.get(name)
    if p is None:
        return None
    src = p if p.find("registers") is not None else ps.get(p.get("derivedFrom"))
    if src is None or src.find("registers") is None:
        return None
    default = _int(src.findtext("resetValue"), _int(root.findtext("resetValue"), 0))
    resets, follows, switches = {}, [], []
    for r in src.find("registers").iter("register"):
        if r.find("dim") is not None or r.findtext("dim"):
            continue                                       # register arrays: kept as plain memory
        off = _int(r.findtext("addressOffset"))
        resets[off] = _int(r.findtext("resetValue"), default) & 0xFFFFFFFF
        fs = _fields(r)
        for f, (lo, w) in sorted(fs.items()):
            rdy = fs.get(f[:-2] + "RDY") if f.endswith("ON") and w == 1 else None
            if rdy and rdy[1] == 1:
                follows.append(f"0x{off:X}:{lo}>{rdy[0]}")
        if "SW" in fs and "SWS" in fs and fs["SW"][1] == fs["SWS"][1]:
            switches.append(f"0x{off:X}:{fs['SW'][0]}:{fs['SW'][1]}>{fs['SWS'][0]}")
    if not follows:
        return None
    return {"resets": '"' + ";".join(f"0x{o:X}=0x{v:X}" for o, v in sorted(resets.items()) if v) + '"',
            "follows": '"' + ";".join(follows) + '"', "switches": '"' + ";".join(switches) + '"'}

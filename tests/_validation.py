"""Helpers for tests/test_validation_*.py: small schematics and boards built part by part, and reference
formulas that share no code with kicad_mcp (complete elliptic integrals for Cohn's exact stripline)."""
from __future__ import annotations

import math
from pathlib import Path

import pcbnew

from kicad_mcp.sch import schematic as SC
from kicad_mcp.app import FOOTPRINT_DIR
from kicad_mcp.design.project import create_project

SYMBOLS = {"R": "Device:R", "C": "Device:C", "L": "Device:L", "D": "Device:LED", "F": "Device:Fuse",
           "FB": "Device:FerriteBead"}
FOOTPRINTS = {"R": "Resistor_SMD:R_0603_1608Metric", "C": "Capacitor_SMD:C_0603_1608Metric",
              "L": "Inductor_SMD:L_0603_1608Metric", "D": "LED_SMD:LED_0603_1608Metric"}
HEADER2 = ("Connector_Generic:Conn_01x02", "IO", "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical")


def schematic(folder, parts: dict, nets: dict, nc=()) -> str:
    """parts {ref: value | (lib_id, value[, footprint])}, nets {name: ["R1.1", ...]}: GND and +names as
    power symbols, the rest as labels. nc: pins marked no-connect."""
    sch = create_project(str(folder), "t")["schematic"]
    for i, (ref, p) in enumerate(parts.items()):
        kind = ref.rstrip("0123456789")
        lib, value, *fp = (SYMBOLS[kind], p) if isinstance(p, str) else p
        SC.add_symbol(sch, lib, 63.5 + (i % 5) * 63.5, 63.5 + (i // 5) * 63.5, ref=ref, value=value,
                      footprint=fp[0] if fp else FOOTPRINTS.get(kind, ""))
    for net, pins in nets.items():
        for pin in pins:
            if net == "GND" or net[0] == "+":
                SC.connect_power(sch, pin, net)
            else:
                SC.label_pin(sch, pin, net)
    for pin in nc:
        SC.add_no_connect(sch, pin)
    return sch


def xy(x: float, y: float):
    return pcbnew.VECTOR2I(round(x * 1e6), round(y * 1e6))


def outline(b, x0=100, y0=50, x1=150, y1=90):
    for a, c in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
        g = pcbnew.PCB_SHAPE(b)
        g.SetShape(pcbnew.SHAPE_T_SEGMENT)
        g.SetStart(xy(*a))
        g.SetEnd(xy(*c))
        g.SetLayer(pcbnew.Edge_Cuts)
        g.SetWidth(100000)
        b.Add(g)


def new_board(path: Path, nets=(), layers: int = 2):
    b = pcbnew.NewBoard(str(path))
    b.SetCopperLayerCount(layers)
    outline(b)
    for n in nets:
        b.Add(pcbnew.NETINFO_ITEM(b, n))
    return b


def track(b, net: str, layer: int, start, end, width: float):
    t = pcbnew.PCB_TRACK(b)
    t.SetStart(xy(*start))
    t.SetEnd(xy(*end))
    t.SetWidth(round(width * 1e6))
    t.SetLayer(layer)
    if net:
        t.SetNet(b.FindNet(net))
    b.Add(t)


def via(b, net: str, at, diameter=0.6, drill=0.3):
    v = pcbnew.PCB_VIA(b)
    v.SetPosition(xy(*at))
    v.SetWidth(round(diameter * 1e6))
    v.SetDrill(round(drill * 1e6))
    if net:
        v.SetNet(b.FindNet(net))
    b.Add(v)


def part(b, lib: str, name: str, ref: str, value: str, x: float, y: float, rot: float = 0, bottom: bool = False):
    fp = pcbnew.FootprintLoad(str(FOOTPRINT_DIR / f"{lib}.pretty"), name)
    fp.SetFPID(pcbnew.LIB_ID(lib, name))
    fp.SetReference(ref)
    fp.SetValue(value)
    b.Add(fp)
    fp.SetPosition(xy(x, y))
    if bottom:
        fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
    fp.SetOrientationDegrees(rot)
    return fp


# ------------------------------------------------------------------ exact stripline (Cohn 1954, 1955)
def _k(k: float) -> float:
    """Complete elliptic integral of the first kind, by the arithmetic-geometric mean."""
    a, b = 1.0, math.sqrt(1 - k * k)
    while abs(a - b) > 1e-15:
        a, b = (a + b) / 2, math.sqrt(a * b)
    return math.pi / 2 / a


def cohn_stripline(w: float, b: float, er: float) -> float:
    """Z0 of a zero-thickness strip centred between planes b apart (exact conformal map)."""
    k = math.tanh(math.pi * w / 2 / b)
    return 30 * math.pi / math.sqrt(er) * _k(math.sqrt(1 - k * k)) / _k(k)


def cohn_coupled(w: float, s: float, b: float, er: float) -> float:
    """Differential impedance of two such strips a gap s apart (exact odd mode, doubled)."""
    k = math.tanh(math.pi * w / 2 / b) / math.tanh(math.pi * (w + s) / 2 / b)
    return 60 * math.pi / math.sqrt(er) * _k(math.sqrt(1 - k * k)) / _k(k)


# ------------------------------------------------------------------ a small board with nothing wrong
def good_board(folder) -> Path:
    """Two headers, a divider and two capacitors, routed on top over a ground pour: ERC, DRC and schematic
    parity are clean. Returns the .kicad_pcb (the schematic is beside it)."""
    from kicad_mcp.design.sync import sync_pcb_from_schematic
    sch = schematic(folder, {"J1": HEADER2, "J2": HEADER2, "R1": "10k", "R2": "1k", "C1": "100n", "C2": "100n"},
                    {"+3V3": ["J1.1", "R1.1", "C1.1", "C2.1"], "GND": ["J1.2", "J2.2", "C1.2", "C2.2", "R2.2"],
                     "SIG": ["J2.1", "R1.2", "R2.1"]})
    SC.add_power_flag(sch, "J1.1")
    SC.add_power_flag(sch, "J1.2")
    pcb = Path(sch).with_suffix(".kicad_pcb")
    sync_pcb_from_schematic(sch, str(pcb))
    b = pcbnew.LoadBoard(str(pcb))
    outline(b, 100, 50, 130, 70)
    for ref, x, y in (("J1", 104, 58), ("J2", 126, 58), ("R1", 115, 58), ("R2", 115, 62), ("C1", 109, 56), ("C2", 109, 64)):
        f = b.FindFootprintByReference(ref)
        f.SetPosition(xy(x, y))
        f.Reference().SetPosition(xy(x, y - (2.4 if ref[0] == "J" else 1.5)))
        f.Value().SetVisible(False)

    def pad(ref, number):
        p = b.FindFootprintByReference(ref).FindPadByNumber(number).GetPosition()
        return p.x / 1e6, p.y / 1e6

    def run(net, *points):
        for a, c in zip(points, points[1:]):
            track(b, net, pcbnew.F_Cu, a, c, 0.3)

    run("+3V3", pad("J1", "1"), (106, 58), (106, 56), pad("C1", "1"))
    run("+3V3", (106, 58), pad("R1", "1"))
    run("+3V3", (106, 58), (106, 64), pad("C2", "1"))
    run("SIG", pad("R1", "2"), pad("J2", "1"))
    run("SIG", pad("R2", "1"), (pad("R2", "1")[0], 60), (120, 60), (120, 58))
    for ref in ("C1", "C2", "R2"):
        x, y = pad(ref, "2")
        run("GND", (x, y), (x + 1.2, y))
        via(b, "GND", (x + 1.2, y))
    z = pcbnew.ZONE(b)
    z.SetLayer(pcbnew.B_Cu)
    z.SetNet(b.FindNet("GND"))
    o = z.Outline()
    o.NewOutline()
    for p in ((100.6, 50.6), (129.4, 50.6), (129.4, 69.4), (100.6, 69.4)):
        o.Append(xy(*p))
    b.Add(z)
    pcbnew.ZONE_FILLER(b).Fill(b.Zones())
    pcbnew.SaveBoard(str(pcb), b)
    return pcb

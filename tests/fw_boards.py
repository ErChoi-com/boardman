"""Boards for the firmware tests, drawn with the server's own tools: a microcontroller with two LEDs (one lit when high, one when low),
a button, a serial header, an LM75B on I2C, a MOSFET and a header pin that nothing explains."""
from __future__ import annotations

import atexit
import shutil
import tempfile
from pathlib import Path

from kicad_mcp.sch import schematic as SC
from kicad_mcp.sim.firmware import pin_name
from kicad_mcp.design.project import create_project
from kicad_mcp.sch.sch_project_more import get_symbol_info

DIR = Path(tempfile.mkdtemp(prefix="boardman-fw-test-"))
_MADE: dict = {}
AROUND = {"U2": ("Sensor_Temperature:LM75B", "LM75B"), "D1": ("Device:LED", "red"), "D2": ("Device:LED", "green"), "R1": ("Device:R", "1k"),
          "R2": ("Device:R", "4k7"), "R3": ("Device:R", "4k7"), "R4": ("Device:R", "1k"), "SW1": ("Switch:SW_Push", "B1"),
          "Q1": ("Transistor_FET:2N7002", "2N7002"), "J1": ("Connector_Generic:Conn_01x04", "uart"), "J2": ("Connector_Generic:Conn_01x02", "aux")}
NETS = {"GND": "U2.4 U2.5 U2.6 U2.7 D1.1 SW1.1 J1.1 Q1.2 J2.1", "+3V3": "U2.8 R2.1 R3.1 D2.2 J1.4", "LED_R": "R1.1", "LA": "R1.2 D1.2",
        "LED_G": "R4.1", "LB": "R4.2 D2.1", "MCU_TX": "J1.2", "MCU_RX": "J1.3", "SCL": "U2.2 R2.2", "SDA": "U2.1 R3.2", "BTN": "SW1.2",
        "MOTOR": "Q1.1", "AUX": "J2.2"}


def draw(sch: str, parts: dict, nets: dict, row: int = 0) -> None:
    """Add the parts and join their pins; a pin of U1 may be given by its name (U1.PA5)."""
    number = {}
    for i, (ref, (lib, value)) in enumerate(parts.items()):
        SC.add_symbol(sch, lib, *((150, 120) if ref == "U1" else (30 + i % 12 * 25, 230 + (row + i // 12) * 30)), ref=ref, value=value)
        if ref == "U1":
            for p in get_symbol_info(lib)["pins"]:
                number.setdefault(pin_name(p["name"]) or p["name"], p["number"])
    for net, pins in nets.items():
        for pin in pins.split():
            if pin.startswith("U1."):
                pin = f"U1.{number.get(pin[3:], pin[3:])}"
            (SC.connect_power if net in ("GND", "+3V3", "+5V") else SC.label_pin)(sch, pin, net)


def board(lib: str, value: str, pins: dict, more: dict | None = None, nets: dict | None = None) -> str:
    """The schematic of a fresh project: the circuit above with this chip as U1, its pins on the circuit's nets ({net: 'PA5'})."""
    if "around" not in _MADE:
        _MADE["around"] = create_project(str(DIR / "around"), "board")["schematic"]
        draw(_MADE["around"], AROUND, NETS)
    where = Path(tempfile.mkdtemp(dir=DIR)) / "p"
    shutil.copytree(DIR / "around", where)
    sch = str(where / "board.kicad_sch")
    joined = {n: " ".join(filter(None, (f"U1.{pins[n]}" if n in pins else "", (nets or {}).get(n)))) for n in (*pins, *(nets or {}))}
    draw(sch, {"U1": (lib, value), **(more or {})}, joined, 1)
    return sch


def once(key, make):
    if key not in _MADE:
        _MADE[key] = make()
    return _MADE[key]


def clean() -> None:
    """After a test file: the next one in the same run starts with an empty folder."""
    _MADE.clear()
    shutil.rmtree(DIR, ignore_errors=True)
    DIR.mkdir(exist_ok=True)


atexit.register(shutil.rmtree, DIR, ignore_errors=True)

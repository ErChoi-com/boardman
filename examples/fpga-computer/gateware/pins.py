"""Writes the pins of ../design/pins.json, which the board's netlist is made from, into chip.json: python pins.py"""
import json
from pathlib import Path

HERE = Path(__file__).parent
chip = HERE / "chip.json"
d = json.loads(chip.read_text(encoding="utf-8"))
d["fpga"]["pins"] = json.loads((HERE.parent / "design" / "pins.json").read_text(encoding="utf-8"))
chip.write_text(json.dumps(d, indent=1) + "\n", encoding="utf-8")

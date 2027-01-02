"""The order files, from the finished board.    python make_order.py BOARD.kicad_pcb FOLDER

Two ways to order the same board:
  friend/   the factory fits what costs no loading fee and the two stick plugs; the rest is soldered by hand
  factory/  the factory fits every small part; only the radio board, the wires and the sticks are left
In the first one nobody prints solder paste where a hand will solder, so those pads arrive flat."""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.environ.get("BOARDMAN", os.path.join(HERE, "../../..")))
import kicad_mcp  # noqa: E402,F401
from kicad_mcp.output import fab  # noqa: E402

BY_HAND = ("SW", "U5", "U6", "U8")          # switches, the triggers' sensors, the switch chip: $3.07 each kind if the factory does it


def main(pcb, folder):
    import pcbnew
    for way in ("friend", "factory"):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.dirname(os.path.abspath(pcb))
            for name in os.listdir(src):
                (shutil.copytree if os.path.isdir(os.path.join(src, name)) else shutil.copy)(os.path.join(src, name), os.path.join(d, name))
            there = os.path.join(d, os.path.basename(pcb))
            got = fab.fab_package(there, fab="jlcpcb", assembly=True, waive=["silk_edge"], out_dir=os.path.join(d, "out"))
            if not got.get("ok"):
                sys.exit(json.dumps(got, indent=1, default=str)[:4000])
            if way == "friend":             # the checks ran on the whole board; now the same board without the hand-soldered parts
                b = pcbnew.LoadBoard(there)
                for f in b.GetFootprints():
                    if f.GetReference().startswith(BY_HAND):
                        f.SetExcludedFromPosFiles(True)
                        f.SetExcludedFromBOM(True)
                        for p in f.Pads():
                            layers = p.GetLayerSet()
                            layers.RemoveLayer(pcbnew.F_Paste)
                            p.SetLayerSet(layers)
                b.Save(there)
                got = fab.fab_package(there, fab="jlcpcb", assembly=True, waive=["silk_edge", "parity", "drc"], out_dir=os.path.join(d, "out2"))
                if not got.get("ok"):
                    sys.exit(json.dumps(got, indent=1, default=str)[:4000])
            to = os.path.join(folder, way)
            shutil.rmtree(to, ignore_errors=True)
            shutil.copytree(os.path.join(d, "out2" if way == "friend" else "out"), to)
            print(way, sorted(os.listdir(to)))


if __name__ == "__main__":
    main(*sys.argv[1:])

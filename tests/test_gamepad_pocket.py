"""The pocket gamepad's sources agree with each other: one pin table, one shape, one netlist, and the board made from them."""
import importlib.util
import re
import shutil
import subprocess
import sys

import pcbnew
import pytest
from conftest import ROOT

HERE = ROOT / "examples" / "gamepad-pocket"


def _load(path):
    spec = importlib.util.spec_from_file_location(path.stem + "_pocket", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture(scope="module")
def board():
    return pcbnew.LoadBoard(str(HERE / "board" / "pocket.kicad_pcb"))


def test_module_pads_carry_the_pin_tables_nets(board):
    pins = _load(HERE / "design" / "pins.py")
    got = {p.GetNumber(): p.GetNetname().split("/")[-1] for p in board.FindFootprintByReference("U3").Pads()}
    assert {str(k): v for k, v in pins.NETS.items()}.items() <= got.items()
    assert all(pins.NETS[p] not in ("SDA", "SCL", "RUMBLE_L", "RUMBLE_R") for p in pins.SLOW & set(pins.NETS))


def test_the_program_takes_every_pin_from_the_table():
    made = subprocess.run([sys.executable, str(HERE / "firmware" / "pins_to_overlay.py")], capture_output=True, text=True)
    assert made.returncode == 0 and "button-gpios" in made.stdout, made.stderr


def test_parts_sit_where_the_shape_says(board):
    shape = _load(HERE / "design" / "shape.py")
    for ref, (x, y, deg) in shape.PLACE.items():
        f = board.FindFootprintByReference(ref)
        assert abs(f.GetX() / 1e6 - 150 - x) < 0.02 and abs(100 - f.GetY() / 1e6 - y) < 0.02, ref
        assert abs((f.GetOrientationDegrees() - deg + 180) % 360 - 180) < 0.1, ref


def test_the_boards_part_numbers_are_the_netlists(board):
    want = {}
    for m in re.finditer(r"^([A-Z]+)(\d+)(?:-[A-Z]+(\d+))? .*LCSC=(C\d+)", (HERE / "design" / "pocket.net").read_text(encoding="utf-8"), re.M):
        want |= {f"{m[1]}{i}": m[4] for i in range(int(m[2]), int(m[3] or m[2]) + 1)}
    assert {f.GetReference(): f.GetFieldText("LCSC") for f in board.GetFootprints() if f.HasField("LCSC") and f.GetFieldText("LCSC")} == want


def test_one_side_and_all_joined(board):
    assert not [f.GetReference() for f in board.GetFootprints() if f.IsFlipped()]
    board.BuildConnectivity()
    assert board.GetConnectivity().GetUnconnectedCount(False) == 0


@pytest.mark.skipif(not shutil.which("ngspice"), reason="needs ngspice")
def test_the_circuits_figures_are_inside_their_limits():
    run = subprocess.run([sys.executable, str(HERE / "simulate" / "circuit.py")], capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("gcc"), reason="needs gcc")
def test_the_programs_logic():
    run = subprocess.run(["sh", str(HERE / "firmware" / "test" / "run.sh")], capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr

"""The cheaper pocket gamepad's sources agree with each other: one pin table, one shape, one netlist, and the board made from them."""
import importlib.util
import os
import re
import shutil
import subprocess
import sys

import pcbnew
import pytest
from conftest import ROOT

HERE = ROOT / "examples" / "gamepad-pocket-lite"


def _load(path):
    spec = importlib.util.spec_from_file_location(path.stem + "_pocket_lite", path)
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


def test_three_legged_parts_have_the_right_net_on_their_lone_leg(board):
    """Their makers' drawings: AO3400A and AO3401A have the drain there, HAL403SO its ground (and not its output, as most sensors do).
    The sensors' footprint was once KiCad's ordinary one, whose numbers count another way round: both triggers would have been dead."""
    want = {"Q1": "CELL+", "Q2": "MOTOR_L", "Q3": "MOTOR_R", "U5": "GND", "U6": "GND"}
    for ref, net in want.items():
        pads = list(board.FindFootprintByReference(ref).Pads())
        x = sorted(pads, key=lambda p: p.GetX())
        lone = x[0] if x[1].GetX() == x[2].GetX() else x[2]
        assert len(pads) == 3 and lone.GetNetname().split("/")[-1] == net, ref


def test_the_factory_lays_the_three_legged_parts_as_drawn(tmp_path):
    """JLCPCB's own drawing of a SOT-23 is KiCad's turned half round. boardman's usual 270 laid all of them across their pads."""
    subprocess.run([sys.executable, str(HERE / "make" / "make_order.py"), str(HERE / "board" / "pocket.kicad_pcb"), str(tmp_path)], check=True, capture_output=True)
    rows = dict(re.findall(r"^(\w+),.*,(\d+)$", (tmp_path / "factory" / "pocket-CPL-JLCPCB.csv").read_text(encoding="utf-8"), re.M))
    assert {k: rows[k] for k in ("Q1", "Q2", "Q3", "U5", "U6")} == {"Q1": "180", "Q2": "180", "Q3": "0", "U5": "180", "U6": "0"}


def test_one_side_and_all_joined(board):
    assert not [f.GetReference() for f in board.GetFootprints() if f.IsFlipped()]
    board.BuildConnectivity()
    assert board.GetConnectivity().GetUnconnectedCount(False) == 0


def test_the_circuits_figures_are_inside_their_limits():
    run = subprocess.run([sys.executable, str(HERE / "simulate" / "circuit.py")], capture_output=True, text=True, encoding="utf-8",
                         env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert run.returncode == 0, run.stdout + run.stderr


def test_the_circuit_still_works_with_every_part_at_the_end_of_its_range():
    run = subprocess.run([sys.executable, str(HERE / "simulate" / "edges.py"), "2"], capture_output=True, text=True, encoding="utf-8",
                         env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert run.returncode == 0, run.stdout + run.stderr


@pytest.mark.skipif(not any(map(shutil.which, ("cc", "gcc", "clang"))), reason="no C compiler")
def test_the_programs_logic(tmp_path):
    cc = next(c for c in ("cc", "gcc", "clang") if shutil.which(c))
    extra = ["-mno-ms-bitfields"] if sys.platform == "win32" else ["-fsanitize=undefined"]      # Windows' gcc has no sanitizer
    test, src = HERE / "firmware" / "test", HERE / "firmware" / "src"
    for name, more in (("logic", []), ("main", ["-I", str(test / "fake"), "-Wno-unused-parameter", "-Wno-sign-compare"])):      # main: the whole loop, a pretended chip
        out = str(tmp_path / f"{name}.exe")
        built = subprocess.run([cc, "-std=gnu11", "-O1", "-Wall", "-Wextra", *extra, *more, "-o", out, str(test / f"test_{name}.c"), str(src / "logic.c"),
                                str(src / "report.c"), "-lm"], capture_output=True, text=True)
        assert built.returncode == 0, built.stderr
        run = subprocess.run([out], capture_output=True, text=True)
        assert run.returncode == 0, run.stdout + run.stderr


def test_home_keeps_its_pull_up():
    """nrf_gpio_pin_dir_set writes the pin's whole setting and so takes HOME's pull-up away: after the first press HOME read as held for good."""
    assert "nrf_gpio_pin_dir_set(" not in (HERE / "firmware" / "src" / "power.c").read_text(encoding="utf-8")

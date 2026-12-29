"""examples/NodeX-F407, the board as saved: the schematic and the board hold the nets its script asks for,
and the board can be ordered.

The files saved until December 2026 joined 19 of its nets in 7 groups (USB D+ with D- among them). Every check that
compared the board with the schematic passed, because both had the same fault: so the comparison here starts from the
script. That the script still draws those nets with the tools of today is test_sch_autoplace.py's
test_every_nodex_sheet_lays_out_with_its_parts_wired."""
from __future__ import annotations

import functools
import importlib.util
import shutil
from pathlib import Path

import kicad_mcp  # noqa: F401
from conftest import fixture

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "NodeX-F407"


@functools.cache
def _script(file="build.py"):
    spec = importlib.util.spec_from_file_location("nodex_" + file[:-3], EXAMPLE / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@fixture
def saved(work):
    """(schematic, board): a copy, since KiCad puts a file of its own beside a project it opens."""
    folder = work / "NodeX-F407"
    shutil.copytree(EXAMPLE / "NodeX-F407", folder, ignore=shutil.ignore_patterns(".kicad-mcp", "fab"))
    return folder / "NodeX-F407.kicad_sch", folder / "NodeX-F407.kicad_pcb"


def test_the_saved_schematic_has_the_nets_the_script_asks_for(saved):
    """Pin by pin, by KiCad's own netlist. Mistake caught: the saved sheets drawn by older tools, two labels on one spot."""
    script = _script()
    names, wrong = script.compare(saved[0])
    assert not wrong and len(names) == len(script.N), wrong


def test_the_comparison_sees_a_joined_a_split_and_a_moved_net(saved, monkeypatch):
    """Mistake caught: a comparison that passes whatever is drawn."""
    script = _script()
    want = {name: list(pins) for name, pins in script.N.items()}
    joined = {**want, "USB_DP_CONN": want["USB_DP_CONN"] + want["USB_DM_CONN"]}
    del joined["USB_DM_CONN"]
    split = {**want, "GND": want["GND"][1:], "GND2": want["GND"][:1]}
    moved = {**want, "SWDIO": ["U1.PA13", "J2.4"], "SWCLK": ["U1.PA14", "J2.2"]}
    for name, nets in (("joined", joined), ("split", split), ("moved", moved)):
        monkeypatch.setattr(script, "N", nets)
        assert script.compare(saved[0])[1], name
    monkeypatch.setattr(script, "N", want)
    monkeypatch.setattr(script, "NC", [p for p in script.NC if p != "U1.PC1"])
    assert script.compare(saved[0])[1] == ["U1.16: on no net here and not marked open"]


def test_the_saved_board_has_the_nets_of_the_schematic(saved):
    """Every pad by its number, not by the board's own word that it agrees."""
    from kicad_mcp.app import load
    _, nets = _script().netlist(saved[0])
    want = {pin: name for name, pins in nets.items() for pin in pins}
    pads = {(f.GetReference(), p.GetNumber()): p.GetNetname().replace("{slash}", "/") for f in load(str(saved[1])).GetFootprints()
            for p in f.Pads() if p.GetNumber() and not f.GetReference().startswith("H")}
    assert pads == {pin: want.get(pin, "") for pin in pads} and set(want) <= set(pads)


def test_the_saved_board_is_laid_out_as_its_script_says(saved, monkeypatch):
    """Each part where pcb.py's PLACED has it, and each track of DRAWN on the front at its width. Mistake caught: the board
    changed by hand and saved, while the script goes on making another one."""
    import sys
    from kicad_mcp.app import load, mm
    monkeypatch.setattr(sys, "path", list(sys.path))        # pcb.py adds its own folder
    script = _script("pcb.py")
    b, x0, y0 = load(str(saved[1])), script.X0, script.Y0
    stands = {f.GetReference(): (mm(f.GetPosition().x) - x0, mm(f.GetPosition().y) - y0, f.GetOrientationDegrees() % 360)
              for f in b.GetFootprints() if not f.GetReference().startswith("H")}
    assert set(stands) == set(script.PLACED)
    assert {r: at for r, at in stands.items() if max(abs(p - q) for p, q in zip(at, script.PLACED[r])) > 0.002} == {}
    names, _ = _script().compare(saved[0])
    tracks = [(t.GetNetname().replace("{slash}", "/"), mm(t.GetWidth()), *(mm(v) for v in (t.GetStart().x, t.GetStart().y, t.GetEnd().x, t.GetEnd().y)))
              for t in b.GetTracks() if t.GetLayerName() == "F.Cu"]
    for net, width, way in script.DRAWN:
        for (ax, ay), (bx, by) in zip(way, way[1:]):
            mid = x0 + (ax + bx) / 2, y0 + (ay + by) / 2
            assert any(n == names[net] and w >= width - 0.002 and _off(mid, *ends) < 0.02 for n, w, *ends in tracks), (net, mid)


def _off(at, ax, ay, bx, by) -> float:
    """How far a point lies from the middle line of a track, mm."""
    long2 = (bx - ax) ** 2 + (by - ay) ** 2
    k = max(0, min(1, ((at[0] - ax) * (bx - ax) + (at[1] - ay) * (by - ay)) / long2)) if long2 else 0
    return ((at[0] - ax - k * (bx - ax)) ** 2 + (at[1] - ay - k * (by - ay)) ** 2) ** 0.5


def _areas(png: str):
    """The connected copper of a one-layer picture: an array with each pixel's area number (0: none). Runs of a row are
    joined to the runs they touch in the row above."""
    import numpy as np
    from PIL import Image
    copper = np.asarray(Image.open(png).convert("L")).astype(int)
    copper = np.abs(copper - copper[0, 0]) > 20       # the corner is outside the board
    out, root, above = np.zeros(copper.shape, dtype=int), [0], []

    def top(a):
        while root[a] != a:
            root[a] = a = root[root[a]]
        return a

    for y, row in enumerate(copper):
        edges = np.flatnonzero(np.diff(np.concatenate(([0], row.astype(int), [0]))))
        here, k = [], 0
        for x0, x1 in zip(edges[::2].tolist(), edges[1::2].tolist()):
            n = 0
            while k < len(above) and above[k][1] <= x0:
                k += 1
            j = k
            while j < len(above) and above[j][0] < x1:
                m = top(above[j][2])
                if n and n != m:
                    root[m] = n
                n, j = n or m, j + 1
            if not n:
                n = len(root)
                root.append(n)
            here.append((x0, x1, n))
            out[y, x0:x1] = n
        above = here
    return np.array([top(a) for a in range(len(root))])[out]


def nets_in_copper(gerbers: Path, pcb: Path, script, sch: Path) -> list[str]:
    """What the copper in the order files joins or leaves open against the script's nets, in words. Only where each pad lies
    is taken from the board: what is connected to what is seen in the Gerbers and the drill files alone."""
    import pcbnew
    from kicad_mcp.app import load
    from kicad_mcp.output import gerber_view as G
    files, _ = G.load_files(str(gerbers))
    board, areas, root = load(str(pcb)), {}, {}
    for layer in ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"):
        r = G.render_gerbers(str(gerbers), str(gerbers.parent / f"{layer}.png"), layers=[layer], dpi=1000)
        areas[layer] = (_areas(r["png"]), r["ext"], r["dpi"] / 25.4)

    def top(a):
        while root.setdefault(a, a) != a:
            a = root[a]
        return a

    def under(layer, x, y):
        a, (x0, _, _, y1), scale = areas[layer]
        n = a[int((y1 - y) * scale), int((x - x0) * scale)]
        return (layer, int(n)) if n else None

    for f in files:
        for x, y, _, plated, end in f.holes if isinstance(f, G.Excellon) else ():
            if plated and "NPTH" not in f.name:
                met = [a for layer in areas for at in ((x, y), end) if at and (a := under(layer, *at))]
                for a in met[1:]:
                    root[top(a)] = top(met[0])
    lies = {}
    for f in board.GetFootprints():
        for p in f.Pads():
            on = ("F.Cu", "B.Cu") if p.GetAttribute() == pcbnew.PAD_ATTRIB_PTH else (board.GetLayerName(p.GetPrincipalLayer()),)
            if p.GetNumber() and p.IsOnCopperLayer():
                at = p.GetPosition()
                lies.setdefault((f.GetReference(), p.GetNumber()), set()).update(
                    top(a) if (a := under(layer, at.x / 1e6, -at.y / 1e6)) else None for layer in on)
    _, nets = script.netlist(sch)
    wrong, owner = [], {}
    for name, pins in sorted(nets.items()):
        got = set().union(*(lies[pin] for pin in pins))
        if len(got) != 1 or None in got:
            wrong.append(f"{name} is in {len(got)} pieces")
        wrong += [f"{name} is joined to {owner[a]}" for a in got if a in owner]
        owner.update(dict.fromkeys(got, name))
    return wrong


def test_the_saved_board_can_be_ordered_and_its_files_are_that_board(saved):
    """The order package made from the board as saved: nothing stands in its way, and the files opened again have the
    board's outline, layers and holes, and the schematic's nets in their copper. Mistake caught: a board that is in the
    repository but that no fab could make."""
    from kicad_mcp.output.fab import fab_package
    from kicad_mcp.output.gerber_view import compare_gerbers_to_board
    sch, pcb = saved
    made = fab_package(str(pcb), fab="jlcpcb")
    assert made["ok"], made
    gerbers = pcb.parent / "fab" / "jlcpcb" / "gerbers"
    out = compare_gerbers_to_board(str(gerbers), str(pcb))
    assert out["ok"], out
    assert nets_in_copper(gerbers, pcb, _script(), sch) == []


def test_the_saved_copper_carries_the_motor_current(saved):
    """Each motor output with all of the 1.3 A, from the driver to the plug. Mistake caught: a load stated where the check
    takes the current to come from, so that it passed 0.15 mm of track at 0 A."""
    from kicad_mcp.checks.copper_check import check_copper
    names, _ = _script().compare(saved[0])
    r = check_copper(str(saved[0]))
    assert r["passed"], [f for f in r["findings"] if not f["ok"]]
    for net in ("MOT_A_P", "MOT_A_N", "MOT_B_P", "MOT_B_N"):
        most = max(f["value"] for f in r["findings"] if f["check"] == "track_current" and f["net"] == names[net].lstrip("/"))
        assert most > 1.29, (net, most)

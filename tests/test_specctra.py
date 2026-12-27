"""Importing an autorouter session (import_ses) adds the session's wires
and, with keep_existing_tracks, keeps every track already on the board with its lock flag as it
was; a session's (placement ...) block never aborts the import or moves a part.

Why: KiCad's ImportSpecctraSES deletes every unlocked track before adding the session's wires
(hand routing lost), and aborts the whole import when the placement block names a reference that
isn't unique on the board. The tool locks tracks around the import and strips placement; these
tests fail if either guard goes. They use a synthetic session, so Freerouting/Java isn't needed.
"""
from __future__ import annotations

from pathlib import Path

import pcbnew
from quality import properties as P

from kicad_mcp.pcb import specctra as A


def _ses(wires, placement=True) -> str:
    """A session in KiCad's own SES dialect: wires [(net, layer, width_mm, [(x, y), ...])]."""
    pl = ("  (placement\n    (resolution um 10)\n    (component \"Resistor_SMD:R_0805_2012Metric\"\n"
          "      (place R1 50000 -50000 front 90)\n      (place R1 60000 -60000 back 0)\n"
          "      (place NOPE 1 -1 front 0)\n    )\n  )\n") if placement else ""
    nets = {}
    for net, layer, w, pts in wires:
        path = " ".join(f"{round(x * 10000)} {round(-y * 10000)}" for x, y in pts)
        nets.setdefault(net, []).append(f"        (wire (path {layer} {round(w * 10000)} {path}))")
    body = "\n".join(f"      (net {n}\n" + "\n".join(ws) + "\n      )" for n, ws in nets.items())
    return ("(session t.ses\n  (base_design t.dsn)\n" + pl + "  (was_is\n  )\n  (routes\n    (resolution um 10)\n"
            "    (parser\n      (host_cad \"KiCad's Pcbnew\")\n      (host_version \"10.0.8\")\n    )\n"
            "    (library_out\n    )\n    (network_out\n" + body + "\n    )\n  )\n)\n")


def _setup(brd):
    from kicad_mcp.pcb import board as B, routing as R
    B.place_footprint(brd, "Resistor_SMD:R_0805_2012Metric", "R1", "1k", 110, 115)
    B.place_footprint(brd, "Resistor_SMD:R_0805_2012Metric", "R2", "1k", 130, 115)
    R.assign_net(brd, "A", ["R1.1", "R2.1"])
    R.assign_net(brd, "B", ["R1.2", "R2.2"])


def _tracks(brd):
    from kicad_mcp import app
    app.forget(brd)
    b = pcbnew.LoadBoard(brd)
    return sorted((t.GetNetname(), round(t.GetStart().x / 1e6, 3), round(t.GetStart().y / 1e6, 3),
                   round(t.GetEnd().x / 1e6, 3), round(t.GetEnd().y / 1e6, 3), bool(t.IsLocked()))
                  for t in b.GetTracks())


def _fp_pos(brd):
    b = pcbnew.LoadBoard(brd)
    return {f.GetReference(): (f.GetPosition().x, f.GetPosition().y, f.GetOrientationDegrees(), f.IsFlipped())
            for f in b.GetFootprints()}


def _gen_existing(rng):
    """1-4 hand-drawn tracks on net B below the parts, each locked or not."""
    n = rng.randint(1, 4)
    return [{"y": 118 + 1.5 * i, "locked": rng.random() < 0.5} for i in range(n)]


def test_import_keeps_existing_tracks_and_their_locks(board):
    """Fails if any pre-existing track is lost or moved, its lock flag changes, the session's wire
    is missing, or a part moves (the placement block names R1 twice, a reference that doesn't exist,
    and other positions)."""
    from kicad_mcp import app
    from kicad_mcp.pcb import routing as R
    _setup(board)
    ses = Path(board).parent / "t.ses"
    ses.write_text(_ses([("A", "F.Cu", 0.25, [(111.0, 112.0), (129.0, 112.0)])]), encoding="utf-8")
    base = Path(board).read_bytes()

    def f(existing):
        Path(board).write_bytes(base)
        app.forget(board)
        for e in existing:
            R.add_track(board, [[112, e["y"]], [128, e["y"]]], width_mm=0.25, net="B")
            if e["locked"]:
                b = app.load(board)
                t = [t for t in b.GetTracks() if abs(t.GetStart().y / 1e6 - e["y"]) < 1e-3][0]
                t.SetLocked(True)
                app.save(b, board)
        before, pos = _tracks(board), _fp_pos(board)
        A.import_ses(board, str(ses), keep_existing_tracks=True)
        return before, pos, _tracks(board), _fp_pos(board)

    def holds(existing, out):
        before, pos, after, pos2 = out
        missing = [t for t in before if t not in after]
        assert not missing, f"tracks lost or their lock changed: {missing}"
        new = [t for t in after if t not in before]
        assert any(t[0] == "A" and t[1:5] == (111.0, 112.0, 129.0, 112.0) for t in new), f"session wire missing: {new}"
        assert pos2 == pos, "import moved a part"

    P.postcondition(f, _gen_existing, holds, seeds=range(6))


def test_without_keep_kicad_replaces_unlocked_tracks(board):
    """keep_existing_tracks=False: unlocked hand tracks go (KiCad's replace), locked ones stay. This is
    the behaviour the lock guard exists to prevent; if it ever stops happening the guard is untested."""
    from kicad_mcp import app
    from kicad_mcp.pcb import routing as R
    _setup(board)
    R.add_track(board, [[112, 118], [128, 118]], width_mm=0.25, net="B")
    R.add_track(board, [[112, 120], [128, 120]], width_mm=0.25, net="B")
    b = app.load(board)
    [t for t in b.GetTracks() if abs(t.GetStart().y / 1e6 - 120) < 1e-3][0].SetLocked(True)
    app.save(b, board)
    ses = Path(board).parent / "t.ses"
    ses.write_text(_ses([("A", "F.Cu", 0.25, [(111.0, 112.0), (129.0, 112.0)])], placement=False), encoding="utf-8")
    A.import_ses(board, str(ses), keep_existing_tracks=False)
    ys = {t[2] for t in _tracks(board) if t[0] == "B"}
    assert ys == {120.0}, f"expected only the locked B track left, got B tracks at y={sorted(ys)}"


def _gen_ses_text(rng):
    """Session text with or without a placement block, placement anywhere, nested parens and quoted
    ')' inside it, and a routes section that must survive untouched."""
    inner = rng.choice(["(place R1 1 2 front 0)", "(place \"R(1)\" 1 2 front 0)", "(component x (place a 1 1 front 0))",
                        "(resolution um 10)(component \"a)b\" (place R2 0 0 back 90))"])
    routes = "(routes (network_out (net A (wire (path F.Cu 10 0 0 1 1)))))"
    blocks = ["(base_design t.dsn)", "(was_is)", routes]
    has = rng.random() < 0.8
    want = "(session t " + " ".join(blocks) + ")"
    if has:
        i = rng.randint(0, len(blocks))
        blocks.insert(i, f"(placement {inner})")
        want = "(session t " + " ".join(blocks[:i]) + (" " if i else "") + " ".join(blocks[i + 1:]) + ")"
        if i == len(blocks) - 1:
            want = "(session t " + " ".join(blocks[:i]) + " )"
    return {"text": "(session t " + " ".join(blocks) + ")", "has": has, "routes": routes, "want": want}


def test_strip_placement_removes_only_the_placement_block(work):
    """Fails if placement text survives, or anything outside it (routes, base_design) changes."""
    def holds(case, out):
        assert "(placement" not in out, out
        assert " ".join(out.split()) == " ".join(case["want"].split()), f"{out!r} != {case['want']!r}"

    P.postcondition(lambda c: A._strip_ses_placement(c["text"]), _gen_ses_text, holds, seeds=range(40))


def test_freerouting_is_archived_and_route_board_is_the_router():
    """Freerouting is no tool any more: neither autoroute nor freerouting_status is registered, the
    server never imports the archived module, and route_board, export_dsn and import_ses still are.
    The archived runner still says what is missing when its JAR isn't there. Mistake caught: the
    slow external router left as a tool agents reach for, or the archive deleted rather than kept."""
    import importlib
    import subprocess
    import sys
    from kicad_mcp import app
    names = set(app._ALL)
    assert {"route_board", "export_dsn", "import_ses"} <= names
    assert not {"autoroute", "freerouting_status"} & names
    probe = "import sys, kicad_mcp; print('kicad_mcp.legacy.freerouting' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=300,
                         cwd=str(Path(__file__).resolve().parents[1]))
    assert out.stdout.strip().splitlines()[-1:] == ["False"], out   # importing the server leaves it alone
    assert not [n for n, (f, *_) in app._ALL.items() if f.__module__.startswith("kicad_mcp.legacy")]
    F = importlib.import_module("kicad_mcp.legacy.freerouting")
    missing = Path("/nonexistent") / "freerouting.jar"
    try:
        F._runtime(missing, "auto")
    except FileNotFoundError as e:
        assert str(missing) in str(e) and "FREEROUTING_JAR" in str(e)
    else:
        raise AssertionError("a missing JAR was not reported")

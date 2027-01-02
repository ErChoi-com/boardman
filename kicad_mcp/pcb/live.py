"""Live tools: act on the board open in a running KiCad PCB editor via the IPC API (kipy).

Needs Preferences > Plugins > 'Enable KiCad API' (kicad_common.json api.enable_server = true)
and a board open in the PCB editor.
"""
from __future__ import annotations

import gc

from ..app import mcp
from ..installed import how_to_get


def _connect(timeout_s: float = 5.0):
    """kipy's connect has no timeout and can block forever; dial in a worker thread."""
    import concurrent.futures as cf
    from kipy import KiCad

    def dial():
        k = KiCad()
        k.ping()
        return k

    ex = cf.ThreadPoolExecutor(max_workers=1)
    try:
        return ex.submit(dial).result(timeout=timeout_s)
    except cf.TimeoutError:
        raise TimeoutError(f"KiCad did not answer within {timeout_s}s") from None
    finally:
        ex.shutdown(wait=False)


def _live_board():
    try:
        k = _connect()
        return k, k.get_board()
    except ImportError as e:
        raise RuntimeError(f"editing the board that is open in KiCad needs the package kicad-python. {how_to_get('live')}") from e
    except Exception as e:  # noqa: BLE001
        why = str(e)
    # The socket of a failed call hangs on the error's own traceback, a loop. Left for later it may be cleared up in a process forked meanwhile (a ProcessPoolExecutor's),
    # and the socket library ends that process.
    gc.collect()
    raise RuntimeError("Could not reach a running KiCad PCB editor over the IPC API. Open the board in KiCad (open_in_kicad), and make sure Preferences > Plugins > "
                       f"'Enable KiCad API' is on. Detail: {why}")


def _info(fp) -> dict:
    from kipy.util.board_layer import BoardLayer
    return {"ref": fp.reference_field.text.value, "value": fp.value_field.text.value,
            "x_mm": round(fp.position.x / 1e6, 4), "y_mm": round(fp.position.y / 1e6, 4),
            "rotation_deg": round(fp.orientation.degrees, 3),
            "side": "bottom" if fp.layer == BoardLayer.BL_B_Cu else "top"}


def _find(board, ref: str):
    for fp in board.get_footprints():
        if fp.reference_field.text.value == ref:
            return fp
    raise KeyError(f"No footprint {ref!r} on the open board")


@mcp.tool()
def live_status() -> dict:
    """Check the connection to a running KiCad and which board is open."""
    k, b = _live_board()
    return {"kicad_version": str(k.get_version()), "board": b.name}


@mcp.tool()
def live_list_footprints() -> list[dict]:
    """List footprints on the board open in the running PCB editor."""
    _, b = _live_board()
    return [_info(fp) for fp in b.get_footprints()]


@mcp.tool()
def live_move_footprints(moves: list[dict]) -> list[dict]:
    """Move footprints in the running PCB editor as ONE undo step.
    moves: [{"ref": "R1", "x_mm": 10, "y_mm": 5, "relative": false, "rotation_deg": 90?}, ...]"""
    from kipy.geometry import Angle, Vector2
    _, b = _live_board()
    fps = []
    for m in moves:
        fp = _find(b, m["ref"])
        if m.get("relative"):
            fp.position = Vector2.from_xy(fp.position.x + int(m["x_mm"] * 1e6), fp.position.y + int(m["y_mm"] * 1e6))
        else:
            fp.position = Vector2.from_xy_mm(m["x_mm"], m["y_mm"])
        if m.get("rotation_deg") is not None:
            fp.orientation = Angle.from_degrees(m["rotation_deg"])
        fps.append(fp)
    commit = b.begin_commit()
    b.update_items(fps)
    b.push_commit(commit, f"MCP: move {', '.join(m['ref'] for m in moves)}")
    return [_info(_find(b, m["ref"])) for m in moves]


@mcp.tool()
def live_move_footprint(ref: str, x_mm: float, y_mm: float, relative: bool = False,
                        rotation_deg: float | None = None) -> dict:
    """Move one footprint in the running PCB editor (undoable with Ctrl+Z; save with live_save)."""
    return live_move_footprints([{"ref": ref, "x_mm": x_mm, "y_mm": y_mm, "relative": relative,
                                  "rotation_deg": rotation_deg}])[0]


@mcp.tool()
def live_flip_footprint(ref: str) -> dict:
    """Flip a footprint to the other side in the running PCB editor."""
    _, b = _live_board()
    b.flip_items(_find(b, ref))
    return _info(_find(b, ref))


@mcp.tool()
def live_selection() -> list[dict]:
    """Footprints currently selected in the running PCB editor."""
    from kipy.board_types import FootprintInstance
    _, b = _live_board()
    return [_info(i) for i in b.get_selection() if isinstance(i, FootprintInstance)]


@mcp.tool()
def live_select(refs: list[str]) -> str:
    """Select footprints in the running PCB editor (to show the user which parts you mean)."""
    _, b = _live_board()
    b.clear_selection()
    b.add_to_selection([_find(b, r) for r in refs])
    return f"Selected {', '.join(refs)}"


@mcp.tool()
def live_refill_zones() -> str:
    """Refill copper zones in the running PCB editor."""
    _, b = _live_board()
    b.refill_zones()
    return "Zones refilled"


@mcp.tool()
def live_revert() -> str:
    """Reload the open board from disk (use after file tools changed it while it was open)."""
    _, b = _live_board()
    b.revert()
    return f"Reverted {b.name} from disk"


@mcp.tool()
def live_save() -> str:
    """Save the board open in the running PCB editor."""
    _, b = _live_board()
    b.save()
    return f"Saved {b.name}"

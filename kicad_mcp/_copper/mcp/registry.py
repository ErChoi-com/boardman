"""Shim for copper's ToolError, plus `ours`: copper's hints name copper's own tools (pcb_route_plan,
pcb_pour, ...); `ours` rewrites them to this server's tools, so a hint names something a client can call."""
import re

_OURS = (  # (copper's words, this server's), most specific first
    (r"pcb_route_plan\(\)", "route_analyze()"),
    (r"\bpcb_route_plan\b", "route_analyze"),
    (r"\bpcb_route_guided\(", "route_board("),
    (r"\bpcb_sync\(\)", "sync_pcb_from_schematic()"),
    (r"\bpcb_setup\(width=\.\.\., height=\.\.\.\)", "set.board_shape(shape='rect', x_mm, y_mm, width_mm, height_mm)"),
    (r"\bpcb_setup\(\)", "set.board_shape(...)"),
    (r"\bpcb_place\(auto=true\)", "auto_place()"),
    (r"\bpcb_place\(moves=\[\.\.\.\]\)", "move.footprints(moves=[...])"),
    (r"\bpcb_pour\(net=", "add.zone(net="),
    (r"\bcheckpoint\(action='restore', id=", "restore_checkpoint(checkpoint_id="),
)


def ours(text):
    """copper's tool names in a message -> this server's."""
    if not isinstance(text, str) or "pcb_" not in text and "checkpoint(" not in text:
        return text
    for a, b in _OURS:
        text = re.sub(a, b, text)
    return text


class ToolError(Exception):
    def __init__(self, message, code=None, fix=None, data=None, **_):
        message, fix = ours(message), ours(fix)
        self.code, self.fix, self.data = code, fix, data
        super().__init__(message + (f" (fix: {fix})" if fix else ""))

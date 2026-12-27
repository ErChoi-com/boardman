"""Recipes: the tool chains for common edits, served as MCP prompts so every client gets them.

Chaining small tools, each checked, is the reliable way to edit a design; a recipe says which
tools, in which order, and what to check between them. Every `tool` or `family.kind` named in
backticks is a real tool (tests/test_recipes.py checks them, so a recipe can't name a stale one).
"""
from __future__ import annotations

from .app import mcp, now_names

_CHECKS = ("Check: `run_erc` and `run_drc` gain no error; `check.edit` with since=<checkpoint id> "
           "lists what changed. If it broke something you can't fix, `restore_checkpoint` and try again.")

RECIPES = {
    "selective_edit": (
        "Change one part of a design and leave the rest as it is.",
        ["`checkpoint` the project.",
         "Make the smallest change: `set.symbol_field`, `replace_symbol`, `reconnect_pin`, `name_net`, "
         "`move.footprint` or `replace_footprint`.",
         "`sync_pcb_from_schematic` if the schematic changed.",
         "`repair_routing`: it rips up only the copper that DRC now rejects, removes dangling stubs and "
         "routes what is open; tracks that are fine stay. To redo whole nets instead: `route_board` with "
         "nets=[...] and ripup='nets'.",
         _CHECKS]),
    "remove_part": (
        "Take a part out of the schematic and the board, and reroute only what it touched.",
        ["`checkpoint` the project.",
         "Note the part's nets: `get.pads` (board_path, ref).",
         "`delete.symbol` (schematic_path, ref).",
         "`lint_schematic`: delete what it reports dangling near the part (`delete.wire`, `delete.label`).",
         "`sync_pcb_from_schematic` with remove_extra=True: the footprint goes.",
         "`repair_routing`: removes the tracks left hanging and joins what is now open.",
         _CHECKS]),
    "move_parts_to_region": (
        "Move a group of parts into an area of the board, keeping every other part where it is.",
        ["`checkpoint` the project.",
         "See what is there now: `items_in_region` (board_path and the rect).",
         "`auto_place` with refs=[the parts] (the others stay put) and constraints={'regions': {ref: "
         "[x0, y0, x1, y1]} for each}; or `move.footprint` for one part to an exact spot. A part that "
         "must not move: `set.footprint_locked`.",
         "`repair_routing`, then `tidy_silkscreen`.",
         _CHECKS,
         "Look at it: `render_3d`."]),
    "fit_edge_connector": (
        "Put a socket a cable plugs into (USB, barrel jack, RJ45) flush with the board edge.",
        ["`check_edge_connectors`: which sockets sit back from the edge, and whether their footprint has "
         "a \"PCB Edge\" marker.",
         "Marked footprint: `auto_place` with refs=[it] puts the marker on the edge. Done.",
         "No marker: `copy_library_footprint` into the project's library, then `get_library_footprint` to "
         "find the mouth (the body side away from the signal pads) and the silk lines past it.",
         "`fp_delete_graphic` each silk line past the mouth (highest index first), and `fp_add_graphic` "
         "kind='text', layer='Dwgs.User', text='PCB Edge' at the mouth's centre.",
         "`set.symbol_field` Footprint to the copy, `sync_pcb_from_schematic`, then `auto_place` with "
         "refs=[it].",
         "`check_edge_connectors` passes; `repair_routing` if the board was routed.",
         _CHECKS]),
}


def _text(name: str) -> str:
    what, steps = RECIPES[name]
    return now_names(what + "\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1)))


def _register(name: str) -> None:
    @mcp.prompt(name=name, description=RECIPES[name][0])
    def recipe() -> str:
        return _text(name)


for _name in RECIPES:
    _register(_name)

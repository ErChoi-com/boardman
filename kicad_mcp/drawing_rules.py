"""The drawing rules, one entry each: what the rule is, which switch turns it off, which number
belongs to it, who draws to it and which findings of the drawing check belong to it.

A rule with a switch is a way to draw that a project may turn off in kicad_mcp_style.json
(set_schematic_style): the layout then stops drawing to it and the check lists it under "off"
instead of judging it; an off rule neither passes nor fails. A rule without a switch always holds:
nothing drawn may overlap anything else, and nothing that changes or hides a connection can be
turned off.

One table drives the style's switches, the check and the README's table; a new rule is one entry
here plus its finding in sch_drawing_check.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    name: str                 # also the switch's name in the style, when it has one
    means: str
    kinds: tuple = ()         # the drawing check's findings that belong to this rule
    switch: bool = True       # False: always holds
    numbers: tuple = ()       # style numbers that only matter while the rule is on
    drawn_by: str = ""        # who draws to it ("" when only the check knows it)
    needs: tuple = ()         # rules that must be on for this one to mean anything


RULES = (
    Rule("no_overlap", "nothing drawn lies on anything else: bodies, pins, texts, labels, flags, power symbols, "
                       "wires through a body or a text, two wires of different nets on one line, the frame and the "
                       "title block; only what is meant to touch touches (a wire at its pin, a label at its wire's end)",
         kinds=("parts_overlap", "wire_through_part", "text_overlap", "wires_overlap", "wire_on_pin",
                "in_title_block", "outside_frame"), switch=False, drawn_by="auto_layout_schematic, route_schematic, tidy_schematic"),
    Rule("connections_shown_true", "what is drawn is what is connected: no two names on one point, no part left "
                                   "without any connection, wires straight and pins on the grid so that ends meet",
         kinds=("labels_on_one_point", "unwired_part", "diagonal_wire", "off_grid"), switch=False,
         drawn_by="every tool that draws"),
    Rule("spacing", "room between things beyond not touching: part bodies at least min_clearance apart, a text at "
                    "least text_room from a foreign wire, pin or text",
         kinds=("too_close", "text_too_close"), numbers=("min_clearance", "text_room", "clearance", "text_clearance",
                                                         "block_gap"),
         drawn_by="auto_layout_schematic"),
    Rule("parts_with_their_circuit", "a hint, never a failure: a small part stands with the circuit it belongs to and is wired to it: not off "
                                     "by itself with only labels or power symbols (which circuit: the part it shares "
                                     "a net with that is not a supply; reference numbers play no part)",
         kinds=("stands_alone",), drawn_by="auto_layout_schematic"),
    Rule("decoupling_at_its_pin", "a capacitor to ground is wired to the pin it serves and stands near it",
         kinds=("floating_cap", "cap_far_from_pin"), numbers=("decap_max",), drawn_by="auto_layout_schematic, decouple"),
    Rule("few_crossings", "wires of different nets cross in at most max_crossings places per sheet",
         kinds=("wires_cross",), numbers=("max_crossings",), drawn_by="route_schematic"),
    Rule("ground_points_down", "ground symbols point down and supplies up; a capacitor's ground side is below its "
                               "other side",
         kinds=("power_sideways", "power_upside_down"), drawn_by="connect_power, wire_power, auto_layout_schematic"),
    Rule("signal_flow", "signals run the style's flow direction, driver to what it drives, and power enters where "
                        "the flow starts",
         kinds=("flow_backwards", "power_entry_late"), numbers=("flow", "flow_share"),
         drawn_by="auto_layout_schematic"),
    Rule("long_wires_become_labels", "a connection longer than label_length is drawn as a pair of labels, not a wire",
         numbers=("label_length",), drawn_by="auto_layout_schematic, route_schematic"),
)
BY_NAME = {r.name: r for r in RULES}
RULE_OF = {k: r for r in RULES for k in r.kinds}
SWITCHES = tuple(r.name for r in RULES if r.switch)


def switched_off(style: dict) -> list[str]:
    """The rules this style turns off, in the table's order."""
    return [r.name for r in RULES if r.switch and not style.get(r.name, True)]


def notes(style: dict) -> list[str]:
    """What a person should know about this combination of switches: a rule that is on while one it
    needs is off (it is not turned on for them)."""
    off = set(switched_off(style))
    return [f"{r.name} is on but needs {n}, which is off: it will not be met"
            for r in RULES if r.name not in off for n in r.needs if n in off]


def table() -> list[dict]:
    """The rules as rows, for get_schematic_style and the README."""
    return [{"rule": r.name, "switch": r.name if r.switch else None, "means": r.means, "numbers": list(r.numbers),
             "drawn_by": r.drawn_by or None, "findings": list(r.kinds)} for r in RULES]

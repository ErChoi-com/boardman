# How arrange_board lays out a board

`place(arrange_board=...)` gives a board to a small search that knows nothing of circuits. What it has to know goes in as a list of
conditions, each a number with a lower bound, an upper bound or both.

    the board  ->  conditions  ->  the search  ->  places
                  (the formulas'       (kicad_mcp/pcb/arrange)
                   and yours)

## The conditions

One entry says what is measured, between which parts, and where it has to lie:

    {"quantity": "gap", "of": ["Y1", "L1"], "lower": 10, "why": "the coil's field reaches the crystal"}

- `quantity`: distance, gap, loop inductance, stray capacitance, voltage drop, temperature rise, to edge (a part to the board's edges), area; length difference, track width and
  wire length are in the list for the router. A quantity that isn't a length is turned into one by its formula and this board's copper.
- `lower`, `upper`: at least one of them. `hard`: whether it must hold (it does unless you say otherwise) or is a wish.
- The board's own conditions come from its circuit (`board_conditions.py`, one function for each kind). Those saved with the project
  (`set(layout_conditions=...)`) and those of the call come on top. Entries on the same things overlap, so yours can only narrow a range.
  If nothing is left of it, the answer names the entries that clash, before anything is placed. So it does with an area too small for the
  parts that have to stand in it.

The answer lists each condition with its range, who set each bound, the value reached and what is left to the nearest bound.

To add a quantity, write one function in `conditions.py`; to add a kind of condition that follows from a circuit, one in
`board_conditions.py`. The search changes for neither.

## The search

Three steps. Each takes a place for every part and gives one back, so each can be left out, repeated or exchanged.

1. **Push and pull** (`rest.py`). The nets draw parts together, parts that overlap push each other away, a little harder all the time, and a
   condition that is missed pulls harder the longer it is missed. All parts move at once. This is how chip placers such as ePlace and
   DREAMPlace work, and Cypress on circuit boards. It starts from the picture that the nets alone make (the slowest ways in which that
   web of springs can swing), laid on the board in eight ways.
2. **Set down** (`setdown.py`). Largest first, each part goes to its best free place near where it came to rest. The best of the eight goes on.
3. **Redo** (`redo.py`). A few parts that stand near each other or hang together are lifted and set down again one after the other, each at
   its best free place. If the layout got no worse, that stays; at first a little worse will do too, less and less as time goes on. A
   condition still missed after everything had its turn twice counts double from then on, up to what an average part costs with all its wires.
   Halfway, a part that more wires cross than is usual on this board gets more room round it (`grow.py`), for the tracks they will become.
   All of them together get no more than the area that is free.

What "better" means is in `layout.py`: mm of wire, plus what crossings, changes of side and missing room cost in mm, plus how far each
condition is outside its bounds times its weight. Hard conditions come first when two layouts are compared. The best free place is found
by branch and bound: a patch of the board is dropped once nothing in it could beat the best place found so far.

Parts under a chip with a grid of balls cost extra where they cover the places its inner balls need for their vias.

## Seeds

The same board, conditions, seed and effort give the same layout, whatever the parts are called. Another seed starts from another picture.
`seeds=4` tries four side by side and keeps the best. `effort` is how many tries each part gets in the last step.

## With the router

`place(arrange_and_route=...)` places, routes and looks where the router got stuck. The parts there get a condition that keeps more room round
them, and the same layout is worked on. When that no longer helps, the next seed is tried. The answer says which seed won and which nets
stayed open on every seed: those are a matter of the design, not of the layout.

## Which side

`sides="top"` puts everything on top, `"both"` lets chips and small parts go below too, and `"small"` only resistors, beads and ceramic
capacitors, which hold by themselves when the other side is soldered. A chip that stands below another takes the way down from its pins, so
`"both"` is for boards that are too small for their chips on one side.

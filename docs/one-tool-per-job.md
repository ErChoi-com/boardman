# One tool per job

What decides whether two tools are one: a caller who wants the job done shouldn't have to choose between two names for it. Two tools
that do the same job on the same thing, chosen or sized another way, are one tool with an argument more. Tools that answer different
questions, look instead of change, or can't be undone the same way stay two, however alike their names are.

The names on the left still answer, for scripts and prompts that use them; the tool list no longer holds them.

## Merged

| Before | Now | Why it is the same job |
| --- | --- | --- |
| `auto_place` | `place(board=...)` | places parts by the rules, as `route(board=...)` routes them: one step on a whole board, under its verb |
| `place(and_route=...)` | `finish_board` | both place, route, make room where the router got stuck and go again; `until="place"` stops after the placing, `place=false` begins with the routing |
| `arrange_board`, `arrange_and_route` | `place(board=...)`, `finish_board` | the placer that takes a list of conditions now stands behind both; the big choices become entries of that list, and `set(layout_conditions=...)` keeps those of your own with the project |
| `placement_trouble`, `get(layout_report=...)` | `check(layout=...)` | both say how a layout stands; one had what is missed and the other what overlaps, so a caller needed both. The answer is the one `finish_board` gives of its own boards |
| `move(footprints=...)`, `move(rotate=...)`, `set(footprint_side=...)` | `move(footprint=...)` | where a part stands is its place, its angle and its side; many parts are a list |
| `set(footprint_locked=...)` | `set(items_locked=...)` | a lock is a lock, on a part (`refs`) as on a track |
| `edit(modify_tracks=...)` | `edit(tracks=...)` | the same change to tracks, chosen by uuid or by net, layer and width |
| `list(vias_by_type=...)` | `list(tracks={'kind': 'via'})` | the same vias; each row says its type and layers |
| `get(board_extents=...)` | `get(board_info=...)` | both are the first look at a board |

Several things in one call: every family takes several kinds and a list for one kind, `move(footprint=[{...}, {...}], align={...})`. They run in
turn and answer one by one. Where files change it is all or nothing. A later one may leave out the file.

## Looked at and left apart

| Pair | Why |
| --- | --- |
| `finish_board` and `place(board=...)`, `route(board=...)` | the whole job tried several ways and judged, against one step that leaves the rest of the board as it is |
| `finish_board` and `explore(layouts=...)` | one lays a board out; the other writes nothing and scores candidates by the project's own weights |
| `check(layout=...)` and `check(board=...)` | the layout in a second or two, with what to change; the whole design (currents, stress, voltages, impedance) in a minute |
| `check(layout=...)` and `check(courtyard_overlaps=...)` | the board as it is, against moves not made yet (`positions`) |
| `check(layout=...)` and `placement_guide` | what is wrong now, against the rules to read once before starting |
| `place(near=...)`, `place(footprint=...)`, `place(footprint_array=...)`, `place(duplicate=...)` | beside another part, at a point from a library, a numbered grid, a copy of one that is there: each needs arguments that mean nothing to the others |
| `move(align=...)`, `move(distribute=...)`, `move(grid=...)` | each works the places out itself; `move(footprint=...)` is told them |
| `delete(tracks=...)` and `delete(track_at=...)` | with a filter left out the first deletes every track, the second only ever the one nearest a point |
| `list(...)` and `get(...)` | rows of many things, against one thing in detail |
| `pcb_apply` and a family with a list | edits of different verbs with one load and one save, against several things under one verb |
| `live(move_footprints=...)` and `move(footprint=...)` | the board open in KiCad's window, undone there, against the file |
| anything that looks and anything that changes | a caller that only looks must be sure that nothing changes |

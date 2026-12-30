# How auto_place lays out a board

A client calls it `place(board=...)`; `placement_trouble` is `check(layout=...)` there, and `finish_board` does what `place_and_route` does. The old names still answer.

**The idea in one line: spread the parts out, keep the wires short, and never break a limit.**

Each part has a least distance to its neighbours and a farthest distance to what it serves. Both are limits. Between them the
placer looks for the layout with the shortest wires, the fewest crossings and the most even room. A layout that misses a limit
is never called done: `ok` is false, and the answer names the limit, the parts, the mm, what that means and what would help.

## The steps

1. **Limits, worked out once.** Every pair of parts gets a least gap; every part that serves a pin gets a farthest distance. From
   the board's stackup and net class, the parts' sizes, and the volts, amps and watts in the intent (`bounds.py`, `place_limits.py`).
2. **Let everything settle.** All parts move at once from random starts, as many as still bring something better: parts push each other apart by their size, nets
   pull their pins together, what is locked stays (`settle.py`). Weights, lengths and steps follow the board and how far it has got. The three that come to rest best are set
   down on the grid, the largest part first, each on the free place nearest where it came to rest (`legalize.py`). A fourth start
   is the older way, one part after another round the main chip.
3. **Shuffle.** Each start gets a short run of simulated annealing and the best one a long run (`place_anneal.py`): move, turn, swap,
   shift a whole group. A move that makes the layout better is kept. One that makes it worse is kept with chance
   `e^(-worse / T)`, and T falls. A move that makes the limits worse, all of them added up, is not made. What a start still
   misses is looked for on its own: moves of the parts that miss it and of what stands round them, during which others may be broken.
4. **Decoupling capacitors as one block.** A chip takes its capacitors along. Which of them serves which pin, and where, is solved
   as a small puzzle of its own each time (`decaps.py`). All other resistors and capacitors stay free.
5. **Check.** Every limit is measured again on the finished layout (`kept.py`).

## What the shuffle adds up

All in mm of wire, so the weights say what a thing is worth in wire.

| What | Formula | Weight |
| --- | --- | --- |
| wire | shortest tree of each net; ground is poured and doesn't count | 1, a switch node 5 |
| crossings | each pair of nets that cross | 2 |
| capacitor to its pin | w d, w = sqrt(least farads on the rail / its farads); a reservoir: its limit against a small one's | 4 |
| hot loop | its length | 3 |
| room missed beside a neighbour | (g - gap)^2 / g for a gap under g | 3 |
| no room for a via between two parts | the same, g = via + 2 clearances | 20 |
| crowding | tile side x (share covered - the board's share)^2, the board in 3 tiles along its longer side | 20 |
| tracks that find no room | mm asked for over 30% of what a tile has copper room for | 3 |
| other wires across a crystal | mm inside the box round it and its capacitors | 5 |
| a limit missed | mm | 1000 |
| via places under a ball-grid chip that another part covers | each | 1 |
| a change of side (boards placed on both) | 1.6 mm for each net that has one | 1 |

**Room.** Spare room goes between the groups first (a chip or plug and what belongs to it), then inside them. The gap g between groups
is where `sum of (sqrt(group's area) + g)^2 = 0.8 x free area`.

**Tracks.** The board in tiles. Each net is drawn along both its L-shaped ways, half on each. Room = layers x area / (track + clearance),
less the pads. It is an estimate, so it is a cost and not a limit. On 16 routed boards the places where the router gave up lay in tiles
fuller than 87% of their board, which is why it is there.

## The limits

L' = nH and C' = pF per mm of track over its plane, from the microstrip formula (0.73 nH and 0.044 pF for a 0.25 mm track on
a 1.6 mm two-layer board, 0.44 nH and 0.075 pF where a plane lies close under it, as on NodeX's four layers).

**At least** (the most of these holds):

| Limit | Formula | Where it comes from |
| --- | --- | --- |
| factory | a table by kind of part | JLCPCB's or NextPCB's published table (`data/part_gaps.json`) |
| copper | track + 2 clearances; via + 2 clearances beside a chip (for a part at its own pin only where the pins are 0.65 mm apart or closer, and you haven't asked for capacitors nearer than 3 mm) | the board's net class |
| volts | IPC-2221 spacing, uncoated outer layer | IPC-2221; the volts from the intent. Nets whose volts it doesn't give are listed under `volts_not_known` |
| heat | where T(r) = P K0(r / l) / (2 pi G) has fallen to 10 C (wet capacitors, other warm parts) or 5 C (crystal, thermistor), on either side of the board; l = sqrt(G / 2h), G = sum of k t | a thin sheet that loses heat to air: general knowledge, checked here against a finite-difference sheet; watts from the intent |
| coils | (V / (4 pi k))^(1/3) between middles, k = 1% | two dipoles: general knowledge |
| bending | T ln(edge strain / (6 T 1 mm / (90 mm)^2)) from edges and screws, for ceramic capacitors | the bend test in Vishay 49088 (JIS C 5101-1 / IEC 60384-1); the fall-off along the board is our assumption |

| escape | under a ball-grid chip every inner pad keeps a place for its via: the middle of four pads, where pitch / sqrt(2) >= half a pad + clearance + half a via. Which pads are left without one is a largest matching (Kuhn) | the chip's pitch and pads, the board's via |

**At most** (the tighter of formula and makers' figure holds):

| Limit | Formula | Makers' figure |
| --- | --- | --- |
| supply capacitor to pin | ripple V t / (I L') - its own length | 3 mm; "as close as possible" in most datasheets |
| ... with more capacitors than pins | the biggest stand in a second row: one capacitor and its gap farther | |
| reservoir | the same with t = C_small ripple V / I | 15 mm |
| crystal, load capacitors | 2 dC / C' ; dC from the load and the gain margin | 5 mm, 3 mm |
| hot loop | ring Vin t / (I L') | 2 x its parts' sizes |
| switch node | no formula | the coil's longer side, our default; never under 1.3 x the shortest tree its pads allow, so that four parts fit round it |
| regulator to chip | drop V w t / (rho I) | |
| feedback and filtered inputs | v t / (Z Cc U) or v C / (Cc U) | 10 mm, our default |
| what belongs to a pin | t / (10 sqrt(L' C')) | 10 mm, our default |
| a plug's protection | V / (L' x 30 A / 0.8 ns) | "near the connector" (TI SLVA680), 10 mm our default |

No limit is less than the two pads can stand from each other. Every number that no file holds (the current step of 50 mA in
1 ns, 5% ripple, ...) is a rule with a default, and the answer lists it under `assumed` until you set it.

## The modules

| File | What it does |
| --- | --- |
| `place_rules.py` | every weight and input: default, range, meaning |
| `bounds.py`, `part_facts.py` | the formulas; the volts, amps and watts they need |
| `place_limits.py`, `part_gaps.py` | the limits, one small unit each |
| `spacing.py`, `track_room.py` | room between parts, evenness, room for tracks |
| `settle.py` | the start |
| `legalize.py` | from where the parts came to rest to places on the grid |
| `via_room.py` | via places under ball-grid chips |
| `decaps.py` | the capacitor block |
| `place_anneal.py`, `placer.py` | the search; what each part is and what it serves |
| `kept.py` | which limits are missed and what would help |
| `trouble.py` | the trouble report: what is open or missed, where, what stands in the way, how much room is missing |
| `place_route.py` | place, route, make room, place again |
| `placement_guide.py` | the rules in words, for whoever steers |

Each can be left out: `start` "grown", `decap_blocks` "off", `spread` "even", `track_weight` 0, `even_weight` 0, `quiet_weight` 0,
`bounds` "fixed", and any limit by its name in `without`.

## When something doesn't fit: report, loop, steering

`placement_trouble` reads a board as it stands. For each connection that KiCad's own check finds open it says which pads, what stands
closest round the tighter end and how many mm are missing there; for each limit missed, what it means and what stands between. For a
chip's pad the room that counts is the strip in front of its side: the share (layers - 1) / layers of that side's pins needs a via, in
as many rows as the side is too short for. `room` in the answer goes back into `auto_place` as `constraints.room`; with
`rules={"start": "here"}` the layout is mended where it stands.

`place_and_route` does that by itself: place, route, read the trouble, make room, place again, and keep the better board, until nothing
is open or two rounds in a row bring nothing.

`placement_guide` gives the rules in words: what the placer does by itself, which few big choices are worth making for it, and every limit
with what it asks, why, and what to do when it is missed. A rule that a limit's number comes from can be changed, but not quietly: the
answer lists it under `loosened`, with the limits that the layout would miss without the change.

## Why these methods

- **Annealing with moves, swaps and turns** was here before. It is the usual way for boards of this size (general knowledge).
- **Settling** is how analytic chip placers start. The wire formula is the weighted average of Hsu, Balabanov and Chang (US 8,689,164);
  the growing push follows ePlace and Cypress (Cornell and NVIDIA, ISPD 2025, boards of 41 to 476 parts), of which only the Cypress
  paper was read. No code of theirs is used. Cypress leaves out heat and noise, and works on a GPU.
- **Crossings** in the cost: Cypress has such a term too, and says they are what makes a board hard to route.
- **The capacitor block** is branch and bound; which capacitor serves which pin is an assignment problem (Hungarian method). Both general
  knowledge.
- **Formulas**: IPC-2221 and the microstrip ones are the calculators' that were here. K0, dipole coupling, V = L di/dt, R = rho l / A are general
  knowledge. JLCPCB's and NextPCB's gap tables, TI SLVA680, Vishay 49088 were read.

## The weights

They were set by hand on small test boards, not fitted. On the sensor board, five seeds each, halving or doubling any one of them changes
the wire by at most 4%, where two seeds differ by 3%. Crossings react more: half their weight gives 15 instead of 9. So none
is delicate, and none is tied to one board.

## How close it comes to the best

On 24 tiny boards (four free parts, every layout on a 1 mm grid tried) one run ends on average 4% above the least cost there is, half of them
within 2%. Twice the steps halve that, so the default is 10000 steps and 1200 more for each part. On real boards nobody knows the least; three seeds of
one board differ by about 3% in wire.

## What it does not do

- `auto_place` alone doesn't know how the router will go. Track room is an estimate. `place_and_route` does, for the time of a routing each round.
- Heat leaves out the board's edges and air flow. Watts must be in the intent.
- On most boards the makers' figure (3 mm for a supply capacitor) is tighter than the formula, which allows 5 to 6 mm at 3.3 V over
  a near plane. The formula takes over on boards without a near plane and for bigger current steps.


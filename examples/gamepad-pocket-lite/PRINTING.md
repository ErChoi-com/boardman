# Printing the case

For any ordinary printer with a 0.4 mm nozzle and a bed of at least 130 x 70 mm. The files in `print/` already lie the right way down.

| File | How many | Lies on | Notes |
|---|---|---|---|
| `front.stl` | 1 | its face | the face takes on the look of the bed: a textured one hides a lot |
| `back.stl` | 1 | its outside | |
| `dpad.stl`, `cap_*.stl` (7) | 1 each | their tops | the letters are sunk 0.4 mm into the tops; a second colour looks good |
| `trigger_left.stl`, `trigger_right.stl` | 1 each | their flat side | |
| `shield.stl` | 1 | flat | keeps the battery off the electronics: don't leave it out |
| `bumper_left.stl`, `bumper_right.stl` | 1 each | their flat side | the 2 mm pins at the ends are their hinge: don't clean them too hard |

- **`shield.stl`** is a sheet only 0.4 mm thick that goes under the battery: two full layers of 0.2 mm, no holes in it.
- **Plastic:** PETG, or PLA if it never stays in a hot car. The levers and the d-pad slide better in PETG.
- **Layers:** 0.16 mm, the caps and levers 0.12 mm if you can.
- **Walls:** 3 lines, 5 layers above and below, 25 % filling. Levers and caps 100 %.
- **Supports:** none. Brim: 3 mm for the caps and levers, none for the shells.
- **Small bridges** over the screw holes in the back and under the caps' rims are meant; they come out fine at 20 mm a second.
- **Fit:** the moving parts have 0.25 to 0.3 mm of air. If yours come out fat, set "XY compensation" (or "horizontal expansion") to -0.1 mm.

Try first: print `cap_A` and `trigger_right`. The cap should slide freely into a 9.6 mm hole up to its rim, the trigger should turn freely on a 3 mm drill.

About 40 g for everything.

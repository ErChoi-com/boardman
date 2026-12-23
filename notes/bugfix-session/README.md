# Saved from the bugfix session

Not part of the program, and not meant for merging. The scripts were written for one container: their paths need adjusting
(`/w` is the source, `/s` the scratch folder; `sweeps/kt.sh` shows how they were run).

- `fab-limits-with-notices.patch`: the fab limits with the notices "costs extra" and "below the recommended ring", taken out
  before PR 25. It applies to 66631ee, not to the merged version, and has a mistake: `_placement`'s `"source"` was
  replaced by accident and must stay `source`.
- `fab-limits/`: checks behind the list below. `sweeps/`: demo boards and KiCad's footprint library before and after.
- `placement/`, `firmware/`: checks for PR 24 and PR 23.

## Open finds

Fab limits (`kicad_mcp/fab.py`, `rules.py`):
1. Hole to hole spacing refuses nothing: KiCad only warns, `below_fab_limits` keeps errors. Before switching it on, 2 layers
   need the page's values (0.2 vias, 0.45 part holes) instead of 0.5. `fab-limits/n.py`
2. `set_design_rules(preset='jlcpcb')` on copper not on record (3 oz) gives 1 oz values without a word. `p.py`
3. The 2 oz pad gap of 0.16 has no test of its own. `mu2.py`
4. `waive=['fab_limits:Q9']` with no such part is ignored silently; a part called `X of Q1` can be accepted as Q1. `n2.py`
5. Pad to track on 4 layers is held to 0.09; the page says 0.1, and 0.09 only at BGA pads.
6. Plated slots under 0.5 mm (2 layers) or 0.35 mm (4 and more) and plain holes aren't checked.
7. Pads with a thinner ring on the back or inside pass, and a lead hole inside a surface pad of the same number. `p.py`, `q.py`
8. Two parts with one reference and `drc` waived: the milder ring isn't told. `n.py`
9. V-cut edges: 0.4 mm, and the cut between two boards is an edge too.

Firmware (`kicad_mcp/firmware.py`):
1. A Pico module's chip is never compared with the pin file's.
2. 328P firmware on a 328PB passes the comparison, but no simulator takes the PB.
3. `DEBUG_UNIT` is one list for all chips; STM32WBA and STM32WLE names are read only as `STM32W`.
4. The `run_firmware` docstring should say that accesses to nowhere aren't reported on AVR.

Placement: no test catches paste-only pads counted towards a part's middle.

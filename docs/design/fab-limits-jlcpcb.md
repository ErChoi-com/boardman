# JLCPCB's limits, read from its own page

Read on 2026-12-22 from <https://jlcpcb.com/capabilities/pcb-capabilities> (the page shows no date). Rigid FR-4 only.
"Extra" means the page says it costs more. Stackup from <https://jlcpcb.com/impedance>, same day.

## Values

| What | 2 layers | 4 layers and more | Ours, 2 layers | Difference |
|---|---|---|---|---|
| Track and gap, 1 oz | 0.10 mm | 0.09 mm (0.076 mm in BGA fan-outs) | 0.127 | Ours is stricter |
| Track and gap, 2 oz | 0.16 mm | 0.15 mm | 0.127 | **Too loose; copper weight isn't looked at** |
| Track and gap, 2.5 / 3.5 / 4.5 oz | 0.20 / 0.25 / 0.30 mm | not offered | 0.127 | **Too loose** |
| Via hole / diameter, no extra cost | 0.2 / 0.45 mm | same | 0.3 / 0.45 | Hole stricter |
| Via hole / diameter, smallest | 0.15 / 0.25 mm, extra | same | | |
| The same, boards up to 1 mm, ENIG or OSP | 0.1 / 0.2 mm, extra | same | | |
| Via diameter over its hole | 0.1 mm, better 0.15 | same | ring 0.075 | Same as "better" |
| Ring of a plated part hole, 1 oz | **0.18 mm at least**, better 0.25 | **0.15 mm at least**, better 0.20 | 0.075 | **Too loose** |
| Ring of a plated part hole, 2 oz | 0.254 mm | 0.254 mm | 0.075 | **Too loose** |
| Hole to hole: vias / part holes | 0.2 / 0.45 mm | same | 0.5 | Stricter |
| Via hole to track | 0.2 mm | same; inner copper 0.2 | 0.2 | Same |
| Plated part hole to track | 0.28 mm, better 0.35 | same; inner copper 0.3 | 0.2 | **Too loose** |
| Plain hole to track | 0.2 mm | same | 0.2 | Same |
| Pads of different nets, surface-mount | 0.15 mm | same | 0.127 | **Too loose** |
| Copper to a routed edge or slot | 0.2 mm | same | 0.3 | Stricter |
| Copper to a V-cut edge | 0.4 mm | same | 0.3 | **Too loose** |
| Smallest plain hole / plated slot / plain slot | 0.5 / 0.5 / 1.0 mm | 0.5 / 0.35 / 1.0 mm | none | Not checked |

- A hole of 0.15 mm always costs extra. A hole of 0.2 or 0.25 mm does when the via is under 0.45 mm.
- The page gives no separate track limit for inner layers. Inner copper is 0.5 oz unless ordered otherwise.
- The impedance page gives 0.2 mm as its smallest via; the capabilities page gives 0.15 mm. We use 0.2.

**Standard 4-layer stackup, 1.6 mm (JLC04161H-7628):** copper 0.035, prepreg 7628 0.2104 (4.4), copper 0.0152, core 1.065 (4.6),
copper 0.0152, prepreg 0.2104, copper 0.035 mm. In brackets: the dielectric constant.

## What gets through today

Planted on a good SenseNode board, commit 0efddd5, with the fab set to JLCPCB. "Order gate" is every check `fab_package` makes before writing.

| Fault | `fab_limits` | Order gate |
|---|---|---|
| Six plated part holes with a 0.10 mm ring (also 0.17) | **Passed** | **Nothing found** |
| Copper set to 2 oz, thin tracks 0.13 mm, project limit 0.127 mm | **Passed** | **Nothing found** |
| V-cut panel of two, track 0.32 mm from the edge | **Passed** | Stopped only by the project's own 0.5 mm rule |
| The same, track 0.05 mm from the edge | Finds one of the two copies. **The cut between the boards isn't treated as an edge** | Stopped, by the outer edge |

## Advice

1. Separate limits for vias and for plated part holes: ring 0.18 mm (2 layers) and 0.15 mm (4 layers and more).
2. Pick limits by copper weight. No weight known: say that 1 oz was assumed. Over 1 oz without limits on record: "not checked".
3. V-cut panels: 0.4 mm from every cut line, not only from the outline.
4. For 4 layers use the values that cost nothing extra (via 0.45 / 0.2 mm), and name anything finer as "costs extra", not as a fault.
5. Leave the stricter values as they are.

Not compared: our PCBWay and OSH Park values. Not tested: the pad gap, plain holes and slots.

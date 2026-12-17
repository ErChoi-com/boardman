# Part scores: run01 gamepad

Order of 5 boards, run date 2026-12-17. BOM 1.43 USD per board for the scored lines, 2 listing(s), listing fees 3.07 USD per order.

- Snapshot `jlcpcb` dated 2026-12-17 (0 days old), digest 7aac22f19ca8cb72fab0a72782b1c41e4ee7502755aeabeb05da434abd0c8e7a: LABELLED SNAPSHOT. Thumbsticks: LCSC prices and stock from the thumbstick shortlist (read 2026-12-16). LDOs: tiers from JLCPCB part pages read 2026-12-17; their prices are estimates; stock not known.

| Line | Pick | By hand | Agrees | Score | Close call | Weight-sensitive |
|---|---|---|---|---|---|---|
| U4 (thumbstick) | C146170 Alps RKJXV1224005 | C146170 | yes | 0.04471 | yes, vs C918854 | no |
| U3 (ldo) | C5446 XC6206P332MR-G | C5446 | yes | 5.077 | no | no |

## U4 (thumbstick)

| Part | MPN | Pass | Score | E | R | C/board | Tier | Why / flags |
|---|---|---|---|---|---|---|---|---|
| C146170 | Alps RKJXV1224005 | yes | 0.04471 | 0.62 | 0.10 | 1.40 USD | extended | lifecycle unknown; missing data: area_mm2; scored with the cautious default; missing data: life_cycles; scored with the cautious default |
| C918854 | Alps RKJXV122400R | yes | 0.04439 | 0.62 | 0.10 | 1.41 USD | extended | missing data: area_mm2; scored with the cautious default; missing data: life_cycles; scored with the cautious default |
| C2685355 | C&K THB001P | yes | 0.008635 | 0.41 | 0.10 | 4.69 USD | extended | unknown: ps_style_cap (counted as absent); missing data: life_cycles; scored with the cautious default |

## U3 (ldo)

| Part | MPN | Pass | Score | E | R | C/board | Tier | Why / flags |
|---|---|---|---|---|---|---|---|---|
| C5446 | XC6206P332MR-G | yes | 5.077 | 0.73 | 0.24 | 0.0348 USD | basic | lifecycle unknown; stock unknown; unknown: thermal_shutdown (counted as absent) |
| C82942 | ME6211C33M5G-N | yes | 0.3639 | 1.00 | 0.24 | 0.6620 USD | extended | lifecycle unknown; stock unknown; unknown: thermal_shutdown (counted as absent) |
| C6186 | AMS1117-3.3 | no | 0 | 0.40 | 0.80 | 0.0564 USD | basic | dropout: worst 1.1 vs <= 1; lifecycle unknown; stock unknown; iq below want: worst 0.005 vs <= 0.001 |

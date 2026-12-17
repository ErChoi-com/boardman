# Part scores: run01 gamepad

Order of 5 boards, run date 2026-12-17. BOM 1.44 USD per board for the scored lines, 2 listing(s), listing fees 3.07 USD per order.

- Snapshot `jlcpcb` dated 2026-12-17 (0 days old), digest 3420ff581b35f89c68cf9e80d32fe7c802db2c088f64e3dbcd7be5f1abab130f: LABELLED SNAPSHOT. Thumbsticks: LCSC prices and stock from the thumbstick shortlist (read 2026-12-16). LDOs: tiers from JLCPCB part pages read 2026-12-17; their prices are estimates; stock not known.

| Line | Pick | By hand | Agrees | Score | Close call | Weight-sensitive |
|---|---|---|---|---|---|---|
| U4 (thumbstick) | C918854 Alps RKJXV122400R | C918854 | yes | 0.04439 | no | no |
| U3 (ldo) | C5446 XC6206P332MR-G | C5446 | yes | 5.077 | no | no |

## U4 (thumbstick)

| Part | MPN | Pass | Score | E | R | C/board | Tier | Why / flags |
|---|---|---|---|---|---|---|---|---|
| C918854 | Alps RKJXV122400R | yes | 0.04439 | 0.62 | 0.10 | 1.41 USD | extended | missing data: area_mm2; scored with the cautious default; missing data: life_cycles; scored with the cautious default |
| C2685355 | C&K THB001P | yes | 0.008635 | 0.41 | 0.10 | 4.69 USD | extended | unknown: ps_style_cap (counted as absent); missing data: life_cycles; scored with the cautious default |
| C146170 | Alps RKJXV1224005 | no | 0 | 0.62 | 0.00 | 1.40 USD | extended | lifecycle 'obsolete' is not allowed (Mouser product page, October copy, 2026-10); missing data: area_mm2; scored with the cautious default; missing data: life_cycles; scored with the cautious default |

## U3 (ldo)

| Part | MPN | Pass | Score | E | R | C/board | Tier | Why / flags |
|---|---|---|---|---|---|---|---|---|
| C5446 | XC6206P332MR-G | yes | 5.077 | 0.73 | 0.24 | 0.0348 USD | basic | lifecycle unknown; stock unknown; unknown: thermal_shutdown (counted as absent) |
| C82942 | ME6211C33M5G-N | yes | 0.3639 | 1.00 | 0.24 | 0.6620 USD | extended | lifecycle unknown; stock unknown; unknown: thermal_shutdown (counted as absent) |
| C6186 | AMS1117-3.3 | no | 0 | 0.40 | 0.80 | 0.0564 USD | basic | dropout: worst 1.1 vs <= 1; lifecycle unknown; stock unknown; iq below want: worst 0.005 vs <= 0.001 |

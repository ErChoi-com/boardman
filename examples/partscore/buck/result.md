# Part scores: buck converter (TPS5430, 7-24 V in, 5 V 2.5 A out)

Order of 5 boards, run date 2026-12-17. BOM 1.12 USD per board for the scored lines, 3 listing(s), listing fees 3.07 USD per order.

- Snapshot `jlcpcb` dated 2026-12-17 (0 days old), digest c6b2803550461004d2be625619982021feae766c8f811c3981d936ef17462289: LABELLED SNAPSHOT. Tiers from JLCPCB part pages read 2026-12-17. Prices: C45783 from its JLCPCB page (stored copy, retrieval date not given); every other price is an estimate. Stock: only C45783 known. Lifecycle: not shown on any page read.

| Line | Pick | By hand | Agrees | Score | Close call | Weight-sensitive |
|---|---|---|---|---|---|---|
| L1 (inductor) | C279918 SWPA8065S150MT | C169384 | no | 0.1712 | no | no |
| COUT (capacitor) | C12891 CL31A226KAHNNNE | C12891 | yes | 0.1712 | no | no |
| D1 (diode) | C8678 SS34 (MDD) | C8678 | yes | 16.34 | no | no |

## L1 (inductor)

| Part | MPN | Pass | Score | E | R | C/board | Tier | Why / flags |
|---|---|---|---|---|---|---|---|---|
| C279918 | SWPA8065S150MT | yes | 0.1712 | 0.84 | 0.30 | 0.9172 USD | extended | lifecycle unknown; stock unknown; missing data: temp_max_c; scored with the cautious default |
| C149574 | MWSA1205-150MT | yes | 0.08301 | 0.85 | 0.10 | 1.07 USD | extended | lifecycle unknown; stock unknown; area_mm2 below want: worst 172.8 vs <= 160; missing data: temp_max_c; scored with the cautious default; unknown: shielded (counted as absent) |
| C169384 | SWRB1205S-150MT | no | - | 0.82 | 0.40 | - | extended | missing data: saturation_current (needed for a hard limit); lifecycle unknown; stock unknown; unknown: shielded (counted as absent) |
| C169383 | SWRB1205S-100MT | no | - | 0.82 | 0.40 | - | extended | inductance: worst 8e-06..1.2e-05 vs 1e-05..2.2e-05; missing data: saturation_current (needed for a hard limit); lifecycle unknown; stock unknown; unknown: shielded (counted as absent) |
| C169385 | SWRB1205S-220MT | no | - | 0.43 | 0.40 | - | extended | inductance: worst 1.76e-05..2.64e-05 vs 1e-05..2.2e-05; missing data: saturation_current (needed for a hard limit); lifecycle unknown; stock unknown; unknown: shielded (counted as absent) |
| C96904 | SWPA5012S150MT | no | - | 0.15 | 0.10 | - | extended | current_rating: worst 0.8 vs >= 2.5; saturation_current: worst 1.2 vs >= 2.9; lifecycle unknown; stock unknown; dcr below want: worst 0.523 vs <= 0.06; missing data: temp_max_c; scored with the cautious default; unknown: shielded (counted as absent) |

## COUT (capacitor)

| Part | MPN | Pass | Score | E | R | C/board | Tier | Why / flags |
|---|---|---|---|---|---|---|---|---|
| C12891 | CL31A226KAHNNNE | yes | 0.1712 | 0.15 | 0.81 | 0.1728 USD | basic | lifecycle unknown; stock unknown |
| C105213 | 1206X226K250CT | yes | 0.107 | 0.15 | 0.81 | 0.8268 USD | extended | lifecycle unknown; stock unknown |
| C45783 | CL21A226MAQNNNE | no | - | 0.37 | 0.62 | - | basic | capacitance: worst 6.16e-06 vs >= 1e-05; lifecycle unknown |

## D1 (diode)

| Part | MPN | Pass | Score | E | R | C/board | Tier | Why / flags |
|---|---|---|---|---|---|---|---|---|
| C8678 | SS34 (MDD) | yes | 16.34 | 0.71 | 0.76 | 0.0332 USD | basic | lifecycle unknown; stock unknown |
| C478723 | SS34 (JH) | yes | 0.9448 | 0.71 | 0.85 | 0.6422 USD | extended | lifecycle unknown; stock unknown |
| C154551 | SS34 (onsemi, SMC) | yes | 0.633 | 0.67 | 0.70 | 0.7372 USD | extended | lifecycle unknown; stock unknown; area_mm2 below want: worst 46.9 vs <= 20 |

Group `output_stage` (L1, COUT), check buck_output_stage: passes: ok

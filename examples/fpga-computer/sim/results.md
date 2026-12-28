# Supplies of the FPGA computer in SPICE

`python run.py` draws the circuits (`*.net`, `models.lib`), runs all of it (about 75 s) and prints every figure with its limit.
`analog.json` holds the power-up and the filters for check(analog).

| | result | limit (where from) | |
|---|---|---|---|
| +3V3 buck, 0.85 A, VIN 4.6 / 5.25 V | ripple 1.5 / 2.0 mVpp; L1 peak 0.97 / 1.03 A, 1.10 A with L -30 % | ILIM 3 A typ. (TLV62569 6.5), isat 3.3 A (intent) | ok |
| +1V2 buck, 0.3 A, the same | 1.6 / 1.7 mVpp; L2 peak 0.44 A, 0.50 A | the same | ok |
| capacitors on +3V3, +1V2 | 48 uF, 50 uF | 52.8 uF: 2 x 22 uF + 20 % (TLV62569 table 4) | ok |
| host port on, 5.0 V source: +5V | 4.73 V, dips to 4.40 V for about 2 ms, then 4.57 V | bucks and LDOs need 3.55 V | ok |
| | the same dip | U12 and U10 VIN 4.5 V min. (TPS2051C, TPD12S016) | below for 2 ms |
| VBUS_HOST at 0.5 A, 5.0 V source | 4.49 V | 4.40 V (intent) | ok |
| the same, 4.75 V source | 4.23 V | the same | fails, so the firmware leaves the port off below 4.65 V |
| drawn from the USB-C source | 1.44 A; 2.0 A for about 2 ms | 1.5 A, least offer the firmware accepts | peak over |
| C74 + 20 % charged at the lowest IOS (0.65 A) | 4.4 ms to 4 V, no FLT | tFLT 6 ms min. | ok |
| PLL supplies' filter at 1.5 MHz | -73 dB; -67 dB with C40 halved | none in a datasheet here | ok |
| video supplies' ferrites with R52 to R54 | -41 dB at 1.5 MHz, no peak | none in the datasheet | ok |
| line out | -3 dB at 154 kHz, -0.07 dB at 20 kHz | audio band | ok |
| power-up | PLL supplies settled at 21.9 ms, video at 33.8 ms | FPGA released at 53 ms | ok |
| U13's I2S pins | 3.3 V for 9 ms while +3.3VA is still off, had the FPGA's pull-ups come first | boardman 0.3 V; PCM5102A 3.9 V absolute | the firmware turns +3.3VA on first |

## What this changed in the design
1. One output capacitor of +3V3 (C7) went, so the buck is inside what TI has proven stable.
2. 0.47 ohm in series with each video ferrite (R52 to R54): without it the filters lift noise near 130 to 190 kHz by 7 to 10 dB.
3. The firmware switches the host port on only when the 5 V input reads at least 4.65 V and the source offers 1.5 A, and turns +3.3VA on before +3V3.

Still open: the iCE40's VCCPLL current is from memory. If it is more than about 0.1 mA, R18 and R19 (100 ohm) drop too much and have to be 1 ohm
(-27 dB at 1.5 MHz is left then).

## Assumptions
- Not modelled: the bucks' control loop (so no load step is given), the TPS2051C's thermal shutdown, cable inductance, capacitors' ESL.
- Ceramics at half their value (the most table 4 allows for), 5 mohm ESR. Coils' DCR 0.1 ohm. C74: 0.1 ohm ESR.
- F1 0.1 ohm (no datasheet here); source 5.0 and 4.75 V at the far end of 0.2 ohm; bucks 90 / 85 % (intent).
- +3V3 carries 0.85 A: the intent's 0.6 A and the 0.25 A it gives the video supplies.
- Ferrites: 120 ohm at 100 MHz, half of it reactive, 0.1 ohm DC: they have no part number, and the peak's size hangs on this.
- iCE40 pull-ups 26 kohm (no Lattice datasheet here). +5V rises in 1 ms, +3V3_AON follows from 1 ms.
- Rise times: TLV62569 tSS 0.8 ms, TPS7A20 tSTR 0.75 ms, TPD12S016 tON 77 us (typical). Delays: the firmware simulation's.
- 80 pins on nets that the memories, the video chip and the USB PHY drive could not be judged at power-up.

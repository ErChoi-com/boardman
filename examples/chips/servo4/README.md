# SERVO4: pulses for four servos

Four pulses, 0.5 to 2.5 ms long every 20 ms, set over plain wires: no SPI, and a reset that is active high.

| Pin | |
|---|---|
| CLOCK | 1 MHz |
| RESET | reset, active high: every servo goes to the middle (1.5 ms) |
| CHANNEL0, CHANNEL1 | which servo |
| WIDTH0 to WIDTH7 | its pulse: 500 us and 8 us for each step |
| LOAD | takes both over on its rising edge; keep them still for 3 clocks after it |
| PULSE0 to PULSE3 | to the servos |
| FRAME | high in the first microsecond of each 20 ms |

# CPU and USB work: state when paused (2026-12-22)

Unfinished. The code on this branch after 675cdcb (jumpers and unfitted parts, bad firmware files, crashes, hangs,
stack overflow, resets, clock notes) was audited only up to ac21c53. Its full test suites last ran on 28bd2bd.

## PWM test on ngspice 42

`test_a_pwm_started_mid_run_is_simulated_edge_for_edge`, seed 0, slice 3: 5.3 mV off, 5 mV allowed. Measured on
ngspice 44.2 with 668e899; ngspice 42 was not available.

- The failing case is within 0.04 mV on 44.2, and 120 random cases within 0.15 mV: not the measuring window, not the
  rounding of the period. The 5.3 mV are 0.80 us too much high time in the slice.
- An ordinary time step lands 1 to 2.5 ns before a corner, and the corner gets no time point: ngspice drops one closer
  than tmax * 5e-5 (2.5 ns here, against edges of 10 ns). 44.2 recovers at the next corner. That 42 doesn't is a guess.
- Tried, no proven fix: the marker source of a running PWM in `Stepper.step` as
  `[0.0, 0.0, self.edge_start - period / 2, period / 4, edge, period / 4, period]`. Edges without a time point: seed 17
  from 109 to 1, seed 73 stays at 84. With no marker the error reaches 2.4 mV.
- Not tried: a smaller tmax, or longer edges.
- A limit from the step sizes: `3.3 * (2 * tmax * 5e-5 + 10e-9) / g`, about 0.1 mV.

## Stress round, first part

| Case | AVR | RP2040 | STM32 (Renode) |
|---|---|---|---|
| Wrong, cut short or empty firmware file | refused or reported | was wrong, now refused or reported | was wrong, now refused or reported |
| Hang, stack overflow, crash, reset loop | reported | reported | reported |
| Another clock | right | right | assumed when not given, now said |
| Two boards at once | right | right | right |
| 60 s run | right | right | wrong: Renode stopped early, cause unknown |

Renode doesn't fault an unaligned word access on a Cortex-M0: not covered. Not yet run: USB unplugged in mid-transfer,
suspend and resume, several USB devices, bouncing buttons, a supply sagging as a motor starts, the co-simulation.
Known failures here: `test_board_e2e` 06, 10b and 12 failed in a container without KiCad's footprint table and 3D models.

## Scripts

Kept as they were run; their paths are those of a container that no longer exists. `stress/`: the cases above and planted
faults. `pwm/`: `sp.patch` makes the copy of `cosim_spice.py` that records time points, `run.py` compares marker shapes,
`one.py` lists the lost edges of two seeds. `regall.sh` runs the firmware suites.

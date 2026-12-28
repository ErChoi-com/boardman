# The live co-simulation

`cosim.Cosim(..., engine="live")`, or `cosimulate(engine="live")`: the board's circuit is baked into a small model that runs inside the
firmware's simulator, in place of ngspice in step with it. `engine="exact"`, the default, is ngspice. The live values are close, not the same:
`circuit` in the answer (`Cosim.live_info()`) gives the largest difference from ngspice that was found, and on which net. Only the co-simulation
uses baked models; every other simulation and check stays on ngspice.

| One 2.8 GHz cloud core, 28 December 2026 | ngspice | live | largest difference | baking |
|---|---|---|---|---|
| Example gamepad, motor off | 25 to 29 s a second | 0.8 to 1.2 s | | 3 s |
| the same, motor on PWM | 820 to 1080 s | 0.9 to 1.2 s | 7 mV, 2 mA | |
| ATmega328P with a pot, an RC filter, an LED and a motor | 23 s | 0.6 to 0.7 s | 1 mV, 4 mA | 3 s |
| Tiny Tapeout's demo board (KiCad's demos, 150 parts, RP2040), 192 kHz PWM | 966 s | 0.4 s | 2 mV | 4 s |

The differences are over 56 slices of 0.5 ms with random inputs: levels, switches, a supply 12 % low to 6 % high, PWMs of any duty. With the motor
held on without a PWM ngspice takes 360 to 550 s a second.

## How a circuit is baked

`kicad_mcp/bake/bake.py`, a plain loop; it knows the parts' equations and no kind of circuit.

1. The netlist's lines become equations (`equations.py`), and those one block: a list of operations that a solver steps through (Rosenbrock
   method of order 3, one sparse elimination a step, after an edge one implicit Euler step). What is stored, and for how long, comes from the equations.
2. Changes go on a list: cuts at the nets where most parts meet, the ones where least comes back first, and coarser shortest times. Each is built,
   run on the same random inputs and timed on this machine. It stays if it is at least 10 % faster and no watched value moves by more than 5 mV or 3 mA from
   the uncut model. `path` in `live_info()` has a line for each, with its cost and why it stayed or went.
3. It stops when a simulated second costs under 50 ms, after 40 changes or after 20 s.
4. Where a PWM runs on, periods that repeat are leapt over: the last one simulated stands for the next, shifted by what each adds. Leaps are used only
   if they give what following every period gives.
5. The model is saved under a name made from the circuit's lines, values and the solver. A changed value, part or seed is another model.
   ngspice then runs random inputs of its own in the background, and the largest difference is kept with the model.

`known.py` has shortcuts, passed in as `hints`: on a board only cuts at supplies are tried. The gamepad bakes in 3 s with it, in 10 to 11 s without, to the same 28 blocks.

`logic.py` does the same for gates: it visits every state a block can reach from power-up, joins the states nobody can tell apart from outside
(partition refinement, as in Moore's and Hopcroft's state minimisation), splits what has too many between its feedback loops, and joins machines again where the result stays small.
A JK flip-flop from 10 gates comes out as 1 bit, an 8-bit counter from 87 gates as 8 bits, a 13-bit one as two machines. No board uses it yet: the co-simulation
has no logic chips in its circuits.

## What it can't do

- A part without an equation there (a transistor model other than level 1, a transmission line, a switch worked by the circuit): the circuit runs in ngspice,
  and `why_exact` names the part.
- More than what was compared: another PWM frequency, a supply further off. The run goes on and `noticed` says what is outside.
- Several PWMs with periods that don't fit each other in one block: every period is followed. That is right but slower; the AVR board above is one.
- Firmware that never sleeps on a fast core: the chip's own simulator is then the slow part. The RP2040 above, polling at 125 MHz, takes 5.4 s a second, the circuit half
  a second of it. Of the gamepad's time about four fifths went into reading one USB register in a loop.
- Exact timing. The firmware sees the circuit at its last slice, as with ngspice, and the blocks see each other up to a few microseconds late.
  A register that firmware polls (USB events, pin levels) may be up to three reads old.
- What ngspice's model of the board leaves out (`cosim.NOT_MODELLED`) is left out here too.

## Where the ideas are from

Rosenbrock method RODAS3 (Sandu et al., 1997); pivots chosen by Markowitz's rule; leaping over periods as in envelope-following simulation of switched circuits;
blocks solved apart that exchange their ends each round, as in waveform relaxation; state minimisation (Moore 1956, Hopcroft 1971).

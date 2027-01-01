# The live co-simulation

`cosim_live.LiveCosim(...)`, or `cosimulate(engine="live")`: the board's circuit is baked into a small model that runs inside the
firmware's simulator, in place of ngspice in step with it. `cosim.Cosim(...)`, `engine="exact"`, is the default and stays ngspice. The live values are close, not the same:
`circuit` in the answer (`LiveCosim.live_info()`) gives the largest difference from ngspice that was found, and on which net.

The live engine is code of its own: `kicad_mcp/bake/`, `kicad_mcp/data/bake/`, `sim/cosim_live.py` and `sim/cosim_live_chips.py`. Nothing else imports it but the tool, when it is
asked for `live`, and one line in `fwsim/worker.mjs`; `cosim.py`, the simulators' backends and the bench know nothing of it, and an exact run is number for number what it was
before. What live runs change (polled registers kept, a longer quantum in Renode, a chip slower than 48 MHz at its own clock) ends with them.

| One 2.8 GHz cloud core, 28 December 2026 | ngspice | live | largest difference | short peaks | baking |
|---|---|---|---|---|---|
| Example gamepad, motor off | 25 to 29 s a second | 0.6 to 0.7 s | 3 mV, 1 mA | 0.16 V, 11 mA | 5 to 10 s |
| the same, motor on PWM | 820 to 1080 s | 0.7 to 1.3 s | | | |
| ATmega328P with a pot, an RC filter, an LED and a motor | 23 s | 0.4 s | 16 mV, 4 mA | 2.7 V, 0.14 A | 2 s |
| Tiny Tapeout's demo board (KiCad's demos, RP2040; 150 parts on the sheet, about 90 passive ones and LEDs in the circuit), 192 kHz PWM | 966 s | 0.4 s | 4 mV | 0.25 V | 7 s |

Largest difference: of a slice's mean, and of the value at its end where the net holds still, over 56 slices of 0.5 ms with random inputs: levels, switches, a
supply 12 % low to 6 % high, PWMs of any duty (`volts`, `amps`). Short peaks: of a slice's lowest and highest value (`peak_volts`, `peak_amps`). What is over within about a
microsecond isn't followed, only its end: the 2.7 V is a spike of some nanoseconds on a MOSFET's gate, and a jump of the gamepad's supply from 4.4 to 5.2 V draws a peak of
495 mA live and 591 mA in ngspice. Over 24 random draws of the gamepad's part values the difference stayed under 5 mV and 1.5 mA. With the motor held on without a PWM ngspice
takes 360 to 550 s a second.

## On circuits it has never seen

560 random circuits (3 to 14 nets, 10 to 50 parts, resistors, capacitors, coils, diodes and MOSFETs in any place and either way round, two inputs with levels and PWMs) against ngspice
with fine steps (`reltol=1e-5`), on inputs that nothing was chosen by: half are within 5 mV, 99 of 100 within 15 mV. Three have no operating point that the solver finds, so they stay on ngspice.
Two rest elsewhere in the first half millisecond, before ngspice has settled. A circuit with two states to rest in, a latch, can start in the other one than ngspice does; the comparison then
shows volts, and `noticed` says not to rely on it. `test_bake.py` keeps three of these circuits.

Fourteen shapes that boards are full of, with parts drawn at random, in about 270 runs: buck and boost converters, an H-bridge, a relay, a MOSFET level shifter, a charge pump,
a ringing coil and capacitor, a Zener clamp, a peak detector, LEDs, transistor stages, a key matrix, a bridge of resistors, a switched supply. Nearly all are within 10 mV, a ringing coil
within 21 mV. Two differ more: a boost converter at 24 V by up to 0.2 V, as its edges take 20 ns in ngspice and no time here, and an H-bridge with every transistor off, which floats.

## How a circuit is baked

`kicad_mcp/bake/bake.py`, a plain loop; it knows the parts' equations and no kind of circuit.

1. The netlist's lines become equations (`equations.py`), and those one block: a list of operations that a solver steps through (Rosenbrock
   method of order 3, one sparse elimination a step, after an edge one implicit Euler step). What is stored, and for how long, comes from the equations.
2. Changes go on a list: cuts at the nets where most parts meet, the ones where least comes back first, and coarser shortest times. Each is built,
   run on the same random inputs and timed on this machine. It stays if it is at least 10 % faster and no watched value moves by more than 5 mV or 3 mA from
   the uncut model with a hundred times finer steps. How fine its own steps are is chosen the same way. `path` in `live_info()` has a line for each, with its cost and why it stayed or went.
   A model that needs more than three times the work of the best one so far is dropped: blocks cut in the wrong place can drive each other apart.
3. It stops when a simulated second costs under 50 ms, after 40 changes or after 20 s. Then the model runs six other sets of inputs; the last changes are taken back
   until it stays within twice those limits: blocks can settle together in one state of a diode and drive each other apart in another.
4. Where a PWM runs on, periods that repeat are leapt over: the last one simulated stands for the next, shifted by what each adds. Leaps are used only
   if they give what following every period gives.
5. The model is saved under a name made from the circuit's lines, values and the solver. A changed value, part or seed is another model.
   ngspice then runs random inputs of its own in the background, and the largest difference is kept with the model.

`known.py` has shortcuts, passed in as `hints`: on a board only cuts at supplies are tried. It halves the gamepad's baking or better, to the same 28 blocks.

`logic.py` does the same for gates: it visits every state a block can reach from power-up, joins the states nobody can tell apart from outside
(partition refinement, as in Moore's and Hopcroft's state minimisation), splits what has too many between its feedback loops, and joins machines again where the result stays small.
The machines then run beside the gates on random inputs; where they differ, which happens with some random gates whose delays race, the gates stay.
A JK flip-flop from 10 gates comes out as 1 bit, an 8-bit counter from 87 gates as 8 bits, a 13-bit one as two machines. No board uses it yet: the co-simulation
has no logic chips in its circuits.

## What it can't do

- A part without an equation there (a transistor model other than level 1, a transmission line, a switch worked by the circuit): the circuit runs in ngspice,
  and `why_exact` names the part.
- More than what was compared: another PWM frequency, a supply further off. The run goes on and `noticed` says what is outside.
- Several PWMs with periods that don't fit each other in one block: every period is followed. That is right but slower; the AVR board above is one.
- Firmware that never sleeps on a fast core: the chip's own simulator is then the slow part. The RP2040 above, polling at 125 MHz, takes 5.4 s a second, the circuit half
  a second of it. Of the gamepad's time about four fifths went into reading one USB register in a loop.
  `LiveCosim(mips=24)`, a chip that computes half as fast, takes a quarter off it.
- Peaks and spikes of a microsecond or less (above).
- Exact timing. The firmware sees the circuit at its last slice, as with ngspice, and the blocks see each other up to a few microseconds late.
  A register that firmware polls (USB events, pin levels) may be up to three reads old.
- What ngspice's model of the board leaves out (`cosim.NOT_MODELLED`) is left out here too.

## Where the ideas are from

Rosenbrock method RODAS3 (Sandu et al., 1997); pivots chosen by Markowitz's rule; leaping over periods as in envelope-following simulation of switched circuits;
blocks solved apart that exchange their ends each round, as in waveform relaxation; state minimisation (Moore 1956, Hopcroft 1971).

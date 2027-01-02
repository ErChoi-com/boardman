# The first built gamepad against the simulation

Nothing here has been built yet. This page is for the first one: what to measure, with what, and which figure the simulation gives for it. Write the
real figure into the last column. Where the two differ by more than "fine", the simulation is wrong somewhere, and that is as useful to know as that
it is right.

You need a multimeter, a ruler or caliper, a phone, a computer, a phone charger and a watch. Figures marked **assumed** rest on a guess of ours about a part
whose data sheet doesn't say; those are the ones most worth measuring.

## Before anything is ordered or soldered

| Measure | With | Drawn or expected | Fine | Real |
|---|---|---|---|---|
| The stick's flat cable on a paper print of the board, 100 % | eyes | reaches the plug with 0.4 to 1.9 mm to spare | it reaches, and isn't bent sharply | |
| Radio board: width, length, pin rows apart | ruler | 17.8, 33, 15.24 mm | within 0.3 mm; the rows must fit | |
| Its USB socket: widest part, with its little legs | caliper | 12.4 mm in a notch of 12.7 | under 12.6 | |
| Battery: thickness, width, length, without wires | caliper | at most 5.6, 20.8, 37.6 mm | not above. Thinner is better: cells swell | |
| JLCPCB's view of the placed parts | eyes | the lone leg of Q1 and Q2 points right, of Q3 left; both plugs have their five small legs on the right | as drawn. If not, don't pay | |

## On the bench, cable in, no battery

| Measure | With | Simulated | Fine | Real |
|---|---|---|---|---|
| VCC to GND | meter, volts | 3.3 V | 3.2 to 3.4 | |
| Stick at rest, at C14, C15, C16, C17 | meter, volts | 1.6 to 1.7 V (**assumed**) | 1.3 to 2.0 | |
| The same, stick pushed all the way | meter | 1.25 V further up or down (**assumed**) | 0.8 to 1.5 | |
| Trigger at rest, at C22 and C23, magnet in the printed trigger | meter | 1.65 V (**assumed**) | 1.3 to 2.0 | |
| The same, trigger pulled fully | meter | 0.9 V further up or down (**assumed**) | 0.15 or more. Less: the magnet is too far away, or both its ends were swapped halfway | |
| Each button alone | the computer's gamepad view | that one and no other | the same | |
| Right stick from end to end, left trigger let go | the same | the trigger stays at 0 | 0 | |

Measure at the end of those capacitors that isn't ground. Touching it with the meter changes the sticks by nothing you could see, and the triggers by about 0.1 %.

## With the battery

| Measure | With | Simulated | Fine | Real |
|---|---|---|---|---|
| Before its plus is soldered: current with the gamepad off | meter, µA, between the wire and the pad | 2 µA for what is on our board; the radio board's share isn't simulated | under 50. Hundreds: one of the radio boards that drain the battery | |
| Current while playing by Bluetooth, no rumble | meter, mA | not simulated; 30 hours would need 14 | under 15 | |
| More with the light on | meter | 2.6 mA | 2 to 4 | |
| More with one motor at full power | meter | 75 mA (**assumed** motor) | 50 to 110 | |
| VCC while both motors start | meter, lowest value | 3.2 V with a cell at 3.4 V | 2.9 or more, and it doesn't restart | |
| Battery voltage against the percent your computer shows | meter | 3.77 V: 30, 3.84 V: 50, 3.95 V: 70, 4.11 V: 90 | within 10 | |
| Time from "battery low" to full, 450 mAh | watch | 5.2 hours | 4 to 6.5 | |
| Warmth of the battery and the radio board meanwhile | hand | not simulated | warm at most. Hot: pull the cable | |

Put the meter in the plus wire before you switch on, and use its 200 mA or 10 A socket for the motors.

## By Bluetooth

| Measure | With | Simulated | Fine | Real |
|---|---|---|---|---|
| Messages a second while a stick moves | a gamepad test page on a computer | 133 | 60 or more; the computer decides | |
| From a press to the end of the radio message | can't be seen without a lab | 4 ms usual, 8.4 at most | it feels immediate beside the cable | |
| Distance in a room, both hands round it | steps | not simulated, and the weakest spot of this layout | 5 m without stutter | |
| 200 presses of every button in a game or test page | count | none missed of 20 363 | none missed | |
| Pair a phone, switch the gamepad to SInput (hold B while switching on), pair the same phone again | phone | both work, and both stay | the same | |
| Switch off and on ten times | phone | back within 15 s each time | the same | |
| Switch the phone's Bluetooth off for a minute | phone | back by itself within 15 s | the same | |
| Cable into a computer in the middle of play, then out | both | the computer takes over at once, then Bluetooth comes back | the same | |
| Switched off by itself when left alone | watch | 10 minutes with a host, 5 without | the same | |
| Hours of play from full to off | watch | 30 is an estimate, not a simulation | tell us | |

## Put the real figures back

The assumed ones live in two places: `USUAL` at the top of `simulate/circuit.py` and `AXES` in `simulate/whole.py`. Replace them by what you measured and run
`circuit.py`, `edges.py` and `whole.py` again. If all three still pass, and the tables above show nothing outside "fine", the simulation has earned
its trust for the next board.

# Building and measuring the gamepad

Nothing has been ordered or built yet. This page says what each part was checked against, what is left for a person to
look at, and which figures to measure, with the simulated value beside each.

## Look at these before ordering

1. **The stick's hole drawing.** Open "Mounting hole dimensions" on
   [Alps Alpine's page for the RKJXV122400R](https://tech.alpsalpine.com/e/products/detail/RKJXV122400R/) and compare it
   with the table below. Only its numbers could be read here, not the picture.
2. **JLCPCB's placement preview.** J1's opening faces the board's top edge; pin 1 of U1, U2, U3 and Q1; the cathodes of
   D1, D2 (pad 1, to GND) and D3 (to +5V).
3. **M1 is not in the parts list.** Choose a 3 V coin motor that takes less than 120 mA and solder its two wires. Put its
   winding's resistance and inductance into `intent.json` (`parts.M1`: `r`, `l`), so that its start and flyback get simulated.

The sticks come without a cap, and assembly services solder them by hand at extra cost.

## The thumbstick (U4, U5)

Alps RKJXV122400R, seen from the side it is mounted on, in mm from the lever, y down:

| What | Where | Maker's hole | Drill here |
|---|---|---|---|
| X potentiometer, pads 1 2 3 | (2.5, 0, -2.5; -8.73) | 1.0 | 1.05 |
| Y potentiometer, pads 4 5 6 | (8.73; -2.5, 0, 2.5) | 1.0 | 1.05 |
| push switch, pads 7 9 / 10 8 | (-3.25, 3.25; 5.75) / (-3.25, 3.25; 10.25) | 1.2 | 1.25 |
| frame legs, to GND | (+-6.325; +-5) | 1.5 | 1.55 |
| plastic pegs | (+-4.3; 0) | 1.6 | 1.65 |

- **Holes.** Every number in the text of the maker's catalogue sheet (drawing 3 is this part) is used and fits. Six
  footprints others drew for this stick or its sister RKJXV1224005 agree within 0.01 mm (two of EasyEDA's are up to 0.27 mm off), among them the one of Alpakka, an
  open controller that is built with the same ordered part. The pins of a distributor's 3D model sit in the same places.
  The sheet gives its 1.0, 1.2 and 1.5 holes +0.1 / 0 mm, so the drills aim at the middle of that. A fab's own spread is a
  little wider, but the pins leave room: 0.85 mm across in the 1.05 holes, 1.11 mm in the 1.55 ones. The 1224005 is discontinued.
- **Copper.** The stick stands on small feet. The sheet marks the areas under them as prohibited for wiring, so the
  footprint keeps tracks, vias and copper off the top side there.
- **Direction.** The output moves to the end terminal on the side the lever is pushed to. That follows from Alpakka's
  board and firmware, for both of its sticks, which are turned differently. So 3.3 V is on the right end of X and on the
  upper end of Y, which is what `logic.c` expects.
- **Push switch.** Two terminals to each contact: the pair at 5.75 and the pair at 10.25 (Alpakka and three other
  footprints; one footprint pairs them the other way). One of each is wired, diagonally opposite, which is right in both cases.

## Every other part

No part number and no pin was wrong. The makers' land-pattern pictures could not be read for any part, only text, so
"fits" means the pads agree with KiCad's own footprint or with footprints others built with, and with the numbers in the
text where there were any.

| Part | Ordered as | Pads | Pins | Left open |
|---|---|---|---|---|
| J1 USB-C | C165948, HRO TYPE-C-31-M-12 | fits; board edge 6.30 mm from the pegs, 5.2 to 6.25 on six other boards. Fine on a bare board; a case wall needs an opening the plug's body fits through | fits | drawing not readable |
| SW1-10, 13 | C318884, XKB TS-1187A | fits | joined terminals as EasyEDA's symbol has them | drawing not readable |
| SW11, 12 | C110293, Alps SKRTLAE010 | fits, outer pads 0.575 mm wide where KiCad has 0.75 (for JLCPCB's hole clearance) | as EasyEDA's symbol | Alps's own edge distance |
| U1 | C80488, STM32F072C8T6 | standard LQFP-48 | all 48 against ST's table | |
| U2 | C7519, USBLC6-2SC6 | fits ST's numbers | fits | |
| U3 | C5446, XC6206P332MR | standard SOT-23 | fits | |
| Q1 | C20917, AO3400A | standard SOT-23 | usual G S D | sheet's text has no pin numbers |
| D1 | C2986030, Everlight, yellow-green, 2.0 V | 0603 | cathode on pad 1 | cathode mark |
| D2 | C2286, red, 1.8-2.4 V | 0603 | cathode on pad 1 | cathode mark |
| D3 | C8598, B5819W | fits | fits | |
| F1 | C69688, 0.5 A hold, 1 A trip, 6 V | fits the maker's numbers | | |
| R8 | C25040, 0.47 ohm 0805, 1/8 W | fits the maker's numbers | | no pulse rating; about 12 W for a few us at plug-in |
| other R, C | see the parts list | fits | | C1's loss of capacitance at 5 V |

What changed on the way: L and R sat 2 mm behind the board's edge in a notch and could not be pressed with a finger; now
the edge is straight and their buttons stand 0.24 mm past it (their travel is 0.2 mm, so a printed shoulder button on top
will feel better, and may be needed). D1 was a 3.3 V green LED on 3.3 V, nearly dark, and sold out.

Stock on 27 December 2026 (JLCPCB's public catalogue data): every part but the sticks was looked up and is in stock, about
$4.00 of parts a board at single-piece prices, without sticks, motor, board and assembly. Look again on the day.

## What to measure

`python examples/gamepad-two-stick/predict.py` prints the simulated figures. Change its `CASES` to the supply and cable
really used first: the spike depends on them more than on the board.

### 1. The plug-in spike

R8 is what stops it. C11 does nothing for it (5.85 V without, 5.86 V with): it is there for the clamp U2 in a static
discharge. So the comparison that shows something is R8 against a piece of wire in its place.

Highest voltage on +5V, at C1:

| Supply and cable | with R8 | without C11 | wire instead of R8 | its peak after |
|---|---|---|---|---|
| 5.0 V, 1 m (0.7 uH, 0.2 ohm) | 4.99 V | 4.99 V | 5.98 V | 8 us |
| 5.0 V, 2 m (1.5 uH, 0.3 ohm) | 5.02 V | 5.02 V | 6.31 V | 11 us |
| 5.5 V, 2 m thick (1.5 uH, 0.1 ohm) | 5.86 V | 5.85 V | 8.58 V, **not on the real board** | 10 us |

- **Supply:** a bench supply at 5.0 V with a 470 uF or larger low-resistance capacitor at the cable's start. An ordinary computer
  port switches on slowly and may show no spike at all.
- **Scope:** 10x probe with the short ground spring across C1, 1 V and 5 us a division, single shot, rising edge at 2 V.
  Plug in ten times and note every one: contacts bounce. With R8 and a short cable there should be hardly any overshoot.
- **Order:** first with R8. The wire comes second, and only if `predict.py` with the real cable stays at 6.0 V or less, as with
  the first row's cable (1 m, at least 0.2 ohm out and back). U3 survives 7 V at most, a thick 2 m cable passes that with a
  wire even at 5.0 V (7.8 V), and the real peak is higher than simulated if C1 has less than its 4.7 uF.
- **Write down** the cable (length, resistance out and back) and put it into `CASES` before comparing.

### 2. The rest

| What | How | Expected |
|---|---|---|
| +5V, idle and rumble at full | meter at C1, 5.0 V supply, 1 m cable | 4.96-4.98 V at 27 mA, 4.79-4.87 V at 160 mA (the fuse is 0.15 to 0.70 ohm) |
| 3.3 V rail | meter at C3 | 3.30 V, 3.23-3.37 V with the regulator's 2 % |
| 3.3 V ripple | scope at C4, rumble on | not simulated |
| supply current, idle | meter in the supply | 24 mA typical for U1 from its datasheet, plus about 2 mA for D1 and 1 mA for the sticks' potentiometers; it swings by 2 mA as D2 blinks without a computer |
| D1, D2 current | voltage over R4, R5, divided by 680 ohm | D1 1.9 mA, D2 1.8 mA |
| stick at rest | `x= y= rx= ry=` in the UART line (115200 baud, J2 pin 5): the raw reading, 0 to 4095 | 2048, up to 445 off by the lever's +-5 degrees |
| stick pushed right, left, up, down | the same | x rises, x falls, y rises, y falls |
| the same in a gamepad tester | on a computer | right is +X, up is -Y: USB counts Y downward, `logic.c` turns it |
| stick's range | the same | not known: the sheet gives 23 degrees each way, not the share of the resistance. If it doesn't come near 0 and 4095, scale it in `logic.c` |
| push of each stick | buttons 9 and 10 | pressed only when pushed |
| L and R | press with a fingertip, no case | not sure: fully pressed, the button is level with the board's edge to 0.04 mm |
| motor drive | scope at M1 pad 2, START + SELECT held | 20 kHz, low 60 % of the time |
| motor voltage at turn-off | the same | not simulated until a motor is chosen; D3 should hold it near 5.4 V |

Then put the measured figure beside each expected one here, the misses included.

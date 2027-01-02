# Pocket gamepad, the cheaper one

![The gamepad seen from above: two sticks, d-pad, A B X Y, Select, Start and Home on the front, bumpers and triggers along the upper edge](gamepad.png)

The same gamepad as [the pocket gamepad](../gamepad-pocket/README.md), 126 x 62 x 14 mm with Bluetooth, USB-C, battery, rumble and part-way
triggers, made for three people: you order, a friend solders, somebody with an ordinary 3D printer makes the case.

**Nothing here has been built.** The figures come from simulators, datasheets and shop pages, and each says which.

| | The pocket gamepad | This one |
|---|---|---|
| Two finished gamepads, without the case | about 111 US dollars | **about 65** |
| One finished gamepad | not worked out at today's prices | **about 48** |
| Soldering by hand | 4 joints | 130 joints, none finer than 1.27 mm apart; or 56 for 8 to 10 dollars more |
| Radio | a module, soldered by the factory | a ready-made radio board with USB, charger and regulator |
| Board | 122 x 58 mm | 99.8 x 58 mm, inside JLCPCB's 2 dollar offer |
| Battery | 350 mAh, on a plug | 350 to 450 mAh, soldered |
| Lost | | motion aiming in Steam, charging stopped when hot or freezing, the charging light (the one light tells it with the cable in), the drift-free sticks' safe 1.8 V supply |

Before tax, before the shipping some shops only tell at checkout, and before what your friend and the printer charge.
The older README says about 163 for two: its board price and shipping were estimates. On JLCPCB's own page (1 Jan 2027) five of those boards are
7.50 and their way to Canada 1.50, and that gives the 111.

## What is where

- [`SHOPPING.md`](SHOPPING.md): what to buy, where, how many, what it cost on the day it was read.
- [`soldering-sheet.pdf`](soldering-sheet.pdf): one page for your friend. [`PRINTING.md`](PRINTING.md): for whoever prints the case.
- [`FIRST-ONE.md`](FIRST-ONE.md): what to measure on the first built one, with what, and which figure the simulation gives for it.
- `design/`: the sources. `pocket.net` is the circuit as text, `pins.py` says which pin does what, `shape.py` holds every measure.
- `make/make_board.py` draws, places, routes and labels the board, `make/make_order.py` writes the order files, `make/make_case.py` makes the case
  (needs CadQuery), `make/check_case.py` looks for parts that touch, `make/make_sheet.py` draws the soldering sheet. The router stops by the clock, so a
  new run may come out a little different: the board that was checked is the one in `board/`.
- `firmware/`: the program, for Zephyr. Its [README](firmware/README.md) has the button combinations.
- Not kept here, because they are made from the above: the order files (`make_order.py board/pocket.kicad_pcb FOLDER`), the pieces to print
  (`make_case.py FOLDER`, then `FOLDER/print`) and the program (`west build`, see its README).
- `simulate/circuit.py`: the circuit's questions, answered by ngspice. `simulate/edges.py`: the same questions for made-up gamepads with every part at the
  end of its range. `simulate/whole.py`: the finished program running in the whole circuit, step by step, in boardman's co-simulation.
  `simulate/at_random.py`: the same with random play. `simulate/cable.py`: the same while the cable goes in and out. Those three need boardman's main of
  2 January 2027 or later, for its model of this radio chip.

## How the work is split

`make_order.py` writes two sets of files for the same board:

- **`friend`** (the usual way): JLCPCB fits the two stick plugs, whose contacts are 0.5 mm apart, and every part it keeps loaded anyway. Those cost
  cents and no loading fee. Left for your friend: the switch chip, two small sensors, 13 switches, the radio board, motors and battery.
- **`factory`**: JLCPCB fits everything but the radio board, motors and battery.

Why not without the factory at all: a plug with 0.5 mm contacts is the one thing here that a first-timer is likely to ruin. Ready-made adapter boards
for it are 26 mm long and have no room in this case, and plugs with wider legs stand too high for the stick's short cable.

## Before ordering

- **JLCPCB shows each part lying on the board before you pay.** Look at the three-legged Q1, Q2, Q3 (the lone leg points right, right, left), at the
  stripes of D6 and D7, at the light D5 and at the two plugs (five small legs on the right). That view, the price for these very files and the real stock can't be seen without uploading.
- **The sticks' flat cables.** Three sources for how far aside the cable sits differ: 12.4, 12.7 and 12.85 mm. The board goes by 12.7, and the cable is
  0.4 to 1.9 mm longer than the way to its plug. Print `board/pocket.kicad_pcb` on paper at 100 % and lay a real stick on it.
- **The radio board.** Sellers use several factories, so measure yours: 33 x 17.8 mm, pin rows 15.24 mm apart, and the middle of the USB
  socket 4.9 mm above the case's back once it lies flat on ours (`USB_Z` in `shape.py`, if the case has to change). Some batches are faulty, and the
  list has no spare when you build two, so try them with the program the day they come. Some made before April 2024 are said to drain the battery when off, flat in about three weeks.
- **The battery**: not thicker than 5.6, wider than 20.8 or longer than 37.6 mm, with its own protection board. A 502035 is the safe choice.
- Ordinary sticks for the first Joy-Con only. Drift-free ones get 3.3 V here instead of the 1.8 V a Joy-Con gives them: not tried, ask the seller.

## Putting it together

1. **Soldering**: the sheet, top to bottom. It starts with the program on the loose radio board and ends with the battery. From then on the board is
   live, and there is no plug to pull: no loose screws or cutters near it, and any later repair starts with taking the battery's plus off.
2. **Front shell face down.** In go seven caps and the d-pad, the bumpers with their foot towards the middle, then the triggers on their pins: first a
   4 x 2 mm magnet with a drop of glue into each, both the same way up, and a spring into the cup beside it.
3. Motors into their rings with foam tape. The battery into its tray with a strip of thin double-sided tape (0.2 to 0.3 mm, no foam), and the printed
   **shield taped onto its back: it keeps the battery off the radio board**. Look once more that every pin there is cut to 1 mm and smooth.
   Never press on the battery. If the back doesn't close easily, something is in the way: don't pull it shut with the screws.
4. A strip of thin tape on the board where each stick lies, the stick on it, its flat cable into the plug, lid closed.
5. Board over the front, so that the posts go through the sticks' ears. Fold the battery's spare wire
   down beside the Home button, and keep it out of the bare patch between the radio board and Home: that's where the antenna sends.
6. Back on, seven M2 x 8 screws. Press everything once more on a computer before the last ones.
7. **Once, when it is closed: show it its sticks.** Hold d-pad right while you switch it on. The light stays on. Push each stick right, let go, push it
   up, let go. It remembers that, and forgets what it learned on the bench.

If a drive shows up where a gamepad should be, the Home switch or its joint at the radio board is bridged to ground.

**Charging:** 100 mA, so about 5 hours. Nothing on this board stops it when the battery is freezing or hot: don't charge below 0 °C or in a hot
car, and not under a pillow. The battery's own protection looks after short circuits and too much or too little voltage.

## What was checked, and how

| What | Result | How |
|---|---|---|
| Tracks, gaps, all parts joined | no fault | KiCad's own checks, `check_board` |
| Parts against their makers' drawings: which leg is which, which way up JLCPCB lays them | two faults found and repaired: the trigger sensors had two legs swapped, and Q1, Q2, Q3 would have been laid a quarter turn round | data sheets, LCSC's own part drawings, `tests/test_gamepad_pocket_lite.py` |
| Worst cases: supplies, filters, motors, battery the wrong way round | 21 figures, all inside their limits | ngspice, `simulate/circuit.py` |
| ... with every part at the end of its range, -10 to 50 °C, battery full to nearly empty | 72 made-up gamepads, none outside what it needs to work | the same, `simulate/edges.py` |
| The program's logic | 1.1 million checks, and 38.7 million of its whole loop with a pretended player, none wrong | plain C, `firmware/test` |
| Settings when the power goes away while they are saved | 70 000 cuts: always the old setting or the new one | Zephyr's flash simulator, `firmware/test/flash` |
| Program and circuit together | every button, stick, trigger and motor does its own job and no other's | co-simulation, `simulate/whole.py` |
| ... with random play | 6 rounds on the finished program, each from switching on, three of them with every part at the end of its range: buttons, sticks, motors and supply keep to the rules | the same, `simulate/at_random.py` |
| ... against a real Linux | pairs, comes back after a lost link, sleeps and wakes, pairs anew, keeps changed buttons | the same, with Linux 6.8 and BlueZ behind a second simulated radio chip |
| ... playing a game | one level of Freedoom from start to exit, every move chosen from the picture on the screen | the same, 10 times slower than real time |
| From switch to the end of the radio packet | 4 ms usual, 8.4 at most, on a link with a turn every 7.5 ms | the same, 115 changes |
| The quick circuit model against ngspice | firing, being hit and opening a door, 0.16 s each: what the program measures differs by under 6 mV in 99.9 % of the looks, by up to 83 mV for a moment while the switch chip turns; motor current by 3.5 mA at most | the same inputs at the same times |
| ... while the cable goes in and out, to a computer or a charger | 17 rounds, 4 of them on the finished program: the computer on the cable takes over, a charger changes nothing, and Bluetooth calls again afterwards | the same, with boardman's USB, `simulate/cable.py` |
| Bluetooth with random play | On the finished program 60 short rounds and five of an hour each, 7.5 hours of play with two hosts, 20 363 presses, 349 pairings: it never froze, no button stayed down, and a host always got back in. The hosts were ordinary ones, phones that hide behind changing addresses, and one from before Bluetooth 4.2 | the gamepad's own Bluetooth code and Zephyr's whole radio part in BabbleSim, `firmware/test/air` |
| What Android, Windows, Linux and Steam ask of a gamepad | 147 answers right, by what the Bluetooth and USB rules want: every description readable, also in small pieces; wrong questions refused; Steam's question answered 40 times in the middle of play. One phone pairs with both the standard and the SInput gamepad, which it couldn't before | the same, `questions.py`. Real phones and Windows weren't there |
| Quick taps on a host that listens only every 50 ms | 347 taps of 20 ms, all seen | plain C, `firmware/test` |
| Bluetooth against a real Linux | pairs, encrypts, rumbles; 1200 presses over all 15 buttons, none missed | an earlier version of the program, in an earlier simulator |
| Cable | seen as an Xbox-type pad or a plain one, every button at its place | the program's USB side asked what Windows and Linux ask |
| Case | 15 printed pieces, 92 bodies with everything pressed and tilted, springs included, nothing collides, no supports needed | 3D check against a model of the stick |
| Joints | none under 1.27 mm apart for your friend | the board file |

**The antenna** is the radio board's own, and it ends up in the middle of the gamepad, not at an edge, which is the one weak spot of this layout. So nothing
metal is allowed near it: the boards have no copper from there to 8.6 mm past its end, Home sits 11 mm below it and the battery ends 2.8 mm above it. What that gives in metres, only a real one shows.

**Left out of the co-simulation:** the antenna and the air's losses, the charger, the resistance of the wires, and everything you touch. Sticks, trigger
sensors, motors and the cell are simple stand-ins built from their data sheets, some of it assumed, as `whole.py` says line by line.

## Only a real board can show

Whether your radio board's USB socket meets the hole, radio range with hands around it, battery life (30 hours or more is an estimate), how the buttons and
triggers feel, Windows and Android, heat, and whether the printed levers wear.

Android is a trademark of Google LLC; Windows of Microsoft; Joy-Con of Nintendo.

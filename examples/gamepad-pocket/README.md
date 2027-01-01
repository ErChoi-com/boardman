# Pocket gamepad

![The gamepad seen from above: two sticks, d-pad, A B X Y, Select, Start and Home on the front, bumpers and triggers along the upper edge](gamepad.png)

A Bluetooth and USB-C gamepad that fits beside a phone in a bag: 126 x 62 x 14 mm, 18 mm over the sticks. Two-layer board with every
machine-placed part on one side, a printed case, sticks and battery on plugs. It works with Android, Windows and Linux.

**Nothing here has been built.** The figures come from simulators, datasheets and price lists, and each says which.

- `design/`: the sources. `pocket.net` is the circuit as text, `pins.py` says which pin does what, `shape.py` holds every measure.
- `make/make_board.py` draws, places, routes and labels the board; `make/make_case.py` makes the case (needs CadQuery);
  `make/check_case.py` looks for parts that touch. The router stops by the clock, so a new run may come out a little different:
  the board that was checked is the one in `board/`.
- `firmware/`: the program, for Zephyr. Its [README](firmware/README.md) has the button combinations.
- `simulate/circuit.py`: the circuit's questions, answered by ngspice.

## What a controller needs, and where it is

| Need | Here | Checked how |
|---|---|---|
| Two sticks with a press | ordinary sticks for the first Joy-Con on a 5-contact plug; drift-free ones for the same Joy-Con fit, those for the Switch 2 don't | fit against a 3D model of the stick |
| Drift | the program learns the centre, follows it while the stick rests, and logs when it wanders far | host tests |
| No dead feel | dead zone 3 %, no jump at its edge, full travel reached | host tests |
| Triggers that feel a part-way pull | magnet and hall sensor, 3 to 5 mm of travel, learns its own range | field worked out, lever tried in the 3D check |
| Bumpers, d-pad, A B X Y, Select, Start, Home | Alps switches sold for 2 million presses; the d-pad rocks on a post, so left and right can't both go down | 3D check, every button pressed in the Bluetooth run |
| Quick, clean presses | the first contact counts, bounce is ignored for 5 ms | 1200 simulated presses, none missed or doubled |
| Rumble | one coin motor on each side, held to 3 V, stops by itself | ngspice and the Bluetooth run |
| Motion aiming | LSM6DSO, in the Steam mode only | its own small model; which way each axis points is open |
| Bluetooth | pairs with encryption, remembers hosts, reconnects | against a real Linux in simulation |
| Cable | USB-C, plays while it charges, seen as an Xbox-type pad by computers or a plain pad by phones | against a real Linux, through Zephyr's USB stand-in |
| Battery | 350 mAh with its own protection, on a plug; put in backwards, at most 11 mA flows | ngspice |
| Safe charging | 189 mA; the charger stops by itself by timer and outside about 0 to 51 °C, measured on the board right under the cell, and the program stops it outside 3 to 42 °C by the radio chip's own temperature | datasheet formulas |
| Knowing the charge | level sent to the host, light when low, off at 3.2 V | host tests |
| Off means off | Home for 3 s, or by itself after 10 minutes; about 10 µA | estimated |
| Static and surges | clamps on both data lines and the supply, a filter before the radio module | ngspice |
| New program without tools | hold Home while plugging in, drop a file on the drive that appears | bootloader starts the program in simulation |
| A way back from a bad program | reset and programming holes, reached with the back off | drawn only |
| Lights | status and charging, seen through the front | worked out |
| Nothing that snaps off in a bag | no fixed cable, levers closed in by the case, sticks 4 mm proud | 3D check |
| Repairs | six screws; sticks, battery and motors come out | 3D check |

## Each part against its price and the work it makes

Price in US dollars for one gamepad. "Special" adds $3.07 to an order, whatever its size. Work: 1 little, 3 much.

| Choice | Price | Gives | Work | Model in the simulation |
|---|---|---|---|---|
| Alps switches x10 | 0.88 | a light, even press | 1 | switch with bounce |
| Hall sensors x2 | 0.20 | part-way triggers that don't wear | 2 | ngspice filter; the sensor itself as a voltage |
| Motors x2 | 1.04 | rumble on both sides | 2 (wires by hand) | coil and resistance, typical values |
| Sticks on a plug | 7.98 the pair | thin, cheap, replaced in minutes | 1 | resistor divider |
| Motion sensor | 1.62 | aiming in Steam | 2 | own small model: readings and identity only |
| Charger BQ24075 | 1.01 | plays while charging, watches temperature | 1 | its datasheet's formulas, no circuit model |
| Radio module, nRF52840 | 7.74 | Bluetooth, USB and days of battery in one part; whether its radio approvals cover this use is not checked | 2 | Renode's chip; radio, encryption, analog inputs and motor drive with trial models |
| 1.8 V for the sensors | 0.06 | safe for any Joy-Con stick, off when asleep | 1 | rise time only |
| Temperature sensor under the cell | 0.02 | charging stops when hot or freezing | 1 | formula |

The radio module is the dearest single part. What the others would mean:

| | nRF52840 module (chosen) | ESP32-WROOM-32E | ESP32-S3-MINI-1 |
|---|---|---|---|
| Price | 7.74 | 3.74 | 4.68 |
| Time on 350 mAh, estimated | 39 to 58 h | 4 to 8 h | 7 to 10 h |
| USB gamepad by cable | yes | no, it has no USB of its own | yes |
| Size on the board | 13 x 18 mm | 18 x 25.5 mm | 15.4 x 20.5 mm |
| Simulation | program, buttons and Bluetooth, with trial models | the emulator starts the program but has no radio | the same |

Four dollars less would cost the cable and most of the battery life.

**Left out, and why:** drift-free sticks as standard ($19 to $30 a pair, or 7 mm more thickness; they plug in later). Triggers that push back
(motors, gears, space). Back buttons (nowhere to rest fingers on a 14 mm body). Headphone socket (Bluetooth gamepads carry no sound on
Windows or Android without a second radio link). Touchpad (no game on these systems needs it). Coloured lights (battery). 8000 reports a second
by cable (this chip's USB stops at 1000). A battery gauge chip (the voltage is enough for a percentage). A 32 kHz crystal (the chip's own clock
will do). Posing as an Xbox pad over Bluetooth (it needs Microsoft's own number, so games that know only Xbox pads want the cable or Steam).
A lid for the sticks (a cloth pouch does it).

## Targets

| | Wanted | Reached | How sure |
|---|---|---|---|
| Size | smaller than a phone, under 15 mm | 126 x 62 x 14 mm, 18 over the sticks | drawn |
| Weight | under 100 g | about 80 g | added up from volumes |
| Press to radio, Bluetooth | under 8 ms usual | 5.2 ms usual, 9.3 worst | simulated, perfect link, to the end of the packet; the host's own share comes on top |
| Press to report, cable | under 4 ms | about 2 ms | worked out |
| Playing time | 20 h | 39 to 58 h, in Steam mode 29 to 44 h, without rumble | estimated |
| Charging | under 3 h | about 2.5 h | worked out |
| Dead zone | 3 % or less | 3 % | host tests |
| Parts on each board | under $20 | $12.76 | price list, 28 Dec 2026 |
| Special parts | 10 or fewer | 10 | price list |

For scale: Gamepadla measures 3.5 to 4.9 ms over Bluetooth for the quickest pads and 13 to 17 ms for the well-known ones, from press to host.

## Cost

US dollars, before tax, duty and currency. (e) marks an estimate; the others were read on the date given.

| | One gamepad |
|---|---|
| Parts placed by the factory | 12.76 (JLCPCB's list, 28 Dec 2026) |
| Placing them | 0.50 (e) |
| Ordinary sticks, pair | 7.98 (Walmart listing, 1 Jan 2027) |
| Battery, 350 mAh, 36 x 20 x 5.2 mm, with plug | 6.95 (Adafruit 2750, 1 Jan 2027) |
| Motors, two | 1.04 (JLCPCB's list) |
| Case in nylon, 34 g | 9.35 ($0.275 a gram, JLC3DP, Aug 2025); your own printer: about 1 |
| Screws, springs, magnets | 1.50 (e) |
| **Together** | **about 40** |

| | Order of 2 | Order of 5 |
|---|---|---|
| The gamepads | 80 | 200 |
| Five bare boards, over 10 cm long so not the $2 offer | 10 (e) | 10 (e) |
| Setup, stencil, placement check | 10 | 10 |
| Ten special parts at $3.07 | 31 | 31 |
| Shipping from three shops | 32 (e) | 35 (e) |
| **Together** | **about 163, or 82 each** | **about 286, or 57 each** |

With drift-free sticks at $30 a pair, add $22 to each.

## Before ordering

- The module has the thinnest stock: 79 on 28 Dec 2026. Look again first. Its bigger-stock sister needs an outside antenna.
- JLCPCB's page shows each part lying on the board before you pay. Look at the USB socket (opening at the top edge), the battery plug
  (its opening towards the middle), the charger, the motion sensor, the module and the three-legged parts. That view, the board's price and the real stock can't be checked without uploading.
- `check_board` names two things that are meant: the 3.3 V regulator has no headroom when the cell is nearly empty (the chip runs on less), and the
  battery plug faces inwards, where the battery is.
- **The sticks' flat cables.** Their contacts are 0.5 mm apart, and the three sources for how far aside the cable sits differ: 12.4, 12.7 and 12.85 mm. The
  board goes by 12.7. Print `board/pocket.kicad_pcb` on paper at 100 % and lay a real stick on it before ordering. The contacts' order agrees in all of them.

## By hand, about an hour for the first

1. First program: three wires to the holes DIO, CLK, GND of the bare board (see the firmware's README). Later ones go over USB.
2. Solder the two motors' wires to the board, 6 cm long.
3. Front shell face down. In go seven caps and the d-pad, the bumpers with their foot towards the middle, then the triggers on their pins:
   first a 4 x 2 mm magnet into each, both the same way up, and a spring between the two pegs (4 mm wide, 10 long, squeezing below 3.3 mm).
4. Stick the motors into their rings and the battery into its tray with thin foam tape.
5. A strip of thin tape on the board where each stick lies, the stick on it, its flat cable into the plug, lid closed.
6. Plug the battery in, lay the board over the front so that the four pins go through the sticks' ears, and fold the battery's spare wire into the
   room beside the Home button, away from the radio module's lower end.
7. Back on, six M2 x 8 self-tapping screws.

## Only a real board can show

Radio range with hands around it, real battery life, how the buttons and triggers feel, stick and motion directions, Windows and Android,
charging, the USB hardware itself, heat, and whether the printed levers wear.

## See also

`examples/gamepad-two-stick` is the older, simpler gamepad: wired, bigger, and the one boardman's tests and demo page use.

`parts/E73-2G4M08S1C.kicad_mod` is from ebastler's marbastlib, under CERN-OHL-P-2.0 (`parts/E73-LICENSE.txt`); its pads and pin names agree with a
second drawing, from nrfmicro. Android is a trademark of Google LLC; Xbox and Windows of Microsoft; Joy-Con of Nintendo.

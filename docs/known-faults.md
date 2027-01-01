# Known faults, for later

Found by audits. None is known to be worse than `main`. Line numbers may have moved.

2. VBAT on a connector [0, 3.6] feeding an MCU plus a 10k pull-up to a GPIO: "not checked", the hint says to list the pin's net under adc.
3. VIN [0, 12] -> series Schottky -> 10k/10k -> ADC 3.3 V: "not checked", reaches about 5.8 V.
4. Regulator behind a fuse or ferrite: stress fails "no voltage known for VF" although VBUS has a range (main too).
5. i2c_order: messages about resistors whose Value it can't read (R0402_4K7_1%, R_0R_0402): 44 on jetson, 8 on vme-wren.
6. VDD typed passive passes when marked no-connect.
8. Windows CI: circuit_props through ngspice.dll; then shrink tests/ci_skips.json.
11. XL4016's reference (1.25 V) has no limits in the table: its datasheet is not read, so ±1 % is taken and said. MP1584's, XL4015's and TPS562200's limits hold at 25 °C only.
12. PWM changed while running: the new shape gets no corners until the old one's next has passed. One slice's mean up to 147 mV of 3.3 V off (165 before), 1.09 V in a 70 Hz -> 81 kHz change; 44.2 too. cosim_spice.py step().
13. A slice ends late (0.26 % on ngspice 42) when an edge falls on its end; at most 3 us. The firmware now runs as long, so it no longer adds up.

## From the whole-version audit of 1684ddf (none worse than main)
- stale copper is judged twice, with different tolerances
- set_design_rules gives JLCPCB boards 0.2 mm hole clearance where its limits ask 0.28 for part holes (data/fabs.json); 1 oz is 0.0347 or 0.035 mm
- value parsing, ground lists and MOSFET handling exist twice
- excluded ERC errors still count (same on main)
- release notes: passed may be None; sublayers is a list; net_lengths raises on unknown nets; "1M" is mega; run_firmware refuses another chip's pin file

## From the audit of the simulation code (86d853b)
The 14 serious ones are repaired, each with a test in tests/test_simulation_audit.py. None of these was seen on a real board.
- a register table's `note` (what it doesn't model: LIS3DH acceleration, INA219 current, TCA9555 inputs) never reaches the user
- LIS3DH BOOT and MCP9808 interrupt clear read back 1 instead of clearing themselves
- generated I2C models: a second register pointer after a repeated START without a STOP is taken as data (read, not run)
- `I2C_ADDR` "48" is address 0x30 without a warning
- a USB input report longer than its endpoint's packet is decoded as several reports; no note of it in LIMITS
- `usbip` on a port in use leaves the simulated USB host paused, and a restarted bench without USB says nothing
- MX25R, IS25WP, GD25LQ and P25Q part numbers match no model (a digit follows the family's name); mind GD25LQ255 and MX25R512F when that changes
- a Renode that can't be started leaves its temporary folder and log file open
- L7805 on a net called VDD is simulated at 8.0 V, and the supply check compares with the same guess
- a rail that collapses after the first slice isn't reported
- PGND, GND1 and VSSA float in the co-simulation; firmware.py takes the first two as ground
- a mistyped ref in `override` or name in `standins`, given to `Cosim` from Python, is ignored: a planted fault is never planted (the `cosimulate` tool refuses it)
- measure_slices gives 50 ms latency for firmware that never reports
- an H-bridge's motor shows only the last transistor's drive (read, not run)
- bench: two switches with the same Value, pressing by label takes the first; a button set to "high" or "closed" counts as released
- LED events of one step are listed LED by LED, not in time order (AVR, RP2040)
- "FC-12M 32.768kHz" is read as a 12 MHz crystal
- the co-simulation's Python hooks on TIM1, 8, 15, 16, 17 and 20 run at every access to those timers: slow for firmware that polls one
- a restart loads the new ELF but keeps the clock of the old one's fuses (AVR; read, not run)
- simulate(): nets /OUT and OUT are given as one
- hid_report.py: a usage range followed by a single usage, a second range, and 4-byte usages give wrong names; a 16-bit maximum written 0x25 0xFF reads 65535

## From the audit of draft pull request 43
- own chips: an output of a module inside the chip that nothing drives and nobody reads stops the build as an undriven wire
- the clock that a program sets (PLL) is held against the pin file's sysclk_hz in run_firmware on F0, F4, F7 and L0; not on an F1 (Renode doesn't give its RCC back) and not on the bench or in cosimulate
- a design file that has a second name (a hard link): the other name keeps the old text
- an STM32F1 as SPI slave with its inputs floating is judged as three dead lines (not reachable while Renode has no SPI for it), and a timer's input capture on an F1 is listed as set up otherwise
- parts list: a part with a tolerance or an MPN among like ones without it goes into their line, or gets a line whose label doesn't say what differs; like parts whose references start with other letters (SW, RST_SW) get lines of their own
- a program that slows its clock at the end of a run is told that its ticks are wrong (F0, F4, F7, L0; read, not run)
- I2C address resistors: two whose Value was never filled in count as alike; 0 ohm and a wire, 10k and 10K0 don't
- a step response with a slow part of 1000 runs gives rise and overshoot without a word (settling is refused)
- "exclude from placement" set on the board alone, a pad's mask opening removed or a pad shrunk by hand: fab says nothing

## Left out of the connection fixes (0e40d2b)
- the router and moving a part with its wires pass over a part whose drawing is missing, without naming it; auto_layout_schematic stops and says only the drawing's name
- sheets used more than once: pins are named by one of the copies
- set_net_class patterns that match no net are not reported
- update_symbol_from_library calls drawings with a name of their own "missing" and does not refresh them
- tidy(grid=...) refuses a sheet drawn on half steps, as putting it on 1.27 mm would join pins: it has no smaller grid of its own accord
- 14 of 15 stock barrel jacks don't tell their mouth: boards stay "partly checked" until the footprint has a PCB Edge marker

## From the audit of 8bb0474
- a DNP fuse in front of an LED: check_design fails with "led_current -6.06 mA"; the LED is off
- an overloaded LED with a test point or header on its anode net is "not checked"; a bare test point drives nothing
- a package of another board in the same out_dir is replaced without a word
- sch_nets.py (name_net, reconnect_pin: each `_Conn(sch, by_name=False)`) builds connections without the project's own references
- schematic_connections_at on a sheet no project uses mixes its pins with another part's net (jetson usb.kicad_sch)

## From the check of 1f4c803 (GO)
- fab.py _foreign: drop .gbr from the pattern (closes the last way to lose hand-made files: no manifest, <board>-JLCPCB.zip and gerbers/<board>-*.gbr); ignore entries of "files" that are not text
- circuit_props.py reads the intent's loads directly: unfitted parts still count there
- a load given as a number on a rail whose only consumer is unfitted: the message should say so

## From the stress test on other people's designs (pull request 66)
- a redraw leaves alone: a sheet that is placed more than once, and one whose sheet boxes carry a bus
- a redraw refuses, after the drawing, a sheet with a pin that its symbol draws at several places (a connector's shield on four sides): it joins only one of them
- panelize: mouse bites at the places KiCad's panel rules give can come nearer to a pad or a track than the board's hole clearance; run_drc on the panel tells them
- tidy(silkscreen=...) takes over four minutes on boards of some 500 parts and more
- a redraw of a keyboard with every switch, diode and light on one sheet takes over six minutes
- a board whose parts are numbered otherwise than its schematic (a keyboard drawn once and placed twice): sync puts the schematic's nets on the
  parts of the same name, which are other parts. It says that old tracks now join two nets, and doesn't guess which part is meant

## Drawings
- a chip of several units is not drawn longer: on examples/fpga-computer, drawn again on a copy, five capacitors of one FPGA pin stay further than decap_max from it
- NodeX-F407, fpga-computer, gamepad-two-stick and room-station still hold their old drawings, in which the check now finds 127, 328, 19 and 58 faults. redraw_schematic takes a copy of each to 0 (fpga-computer: 5) with the same netlist
- a PWR_FLAG put on a finished sheet (add_power_flag) goes where nothing overlaps, and can come nearer than text_gap to a pin or its number: examples/NodeX-F407/build.py leaves three such places
- NodeX's build.py: C54 lands 49 mm from its pin on the motor sheet, as the pin carries three capacitors there
- a chip with many supply pins is drawn wide (the STM32F405: 140 mm), as each pin has its own capacitor over it at the style's gaps; one bus over all of them would be narrower but puts some capacitors past decap_max
- about a fifth of the nets between two pins are named on dense random sheets, because no wire within the gaps was found

## Laying out a board (finish_board, route_board, auto_place)
- widths for a stated current are worked out for outer copper; a track on an inner layer needs about 2.6 times that (IPC-2221), and check_copper is what says so
- a power track can't be wider than the room at the pin it goes to: the 0.45 mm pads of a DRV8833 (HTSSOP-16) leave 0.45 mm, and 1.5 A over 10 C wants 0.53 mm (benchmarks/boards/rover.net). route_board lays it thin there and at its width from where that fits; what is too thin for its current even so is named under power_too_thin
- check_copper doesn't follow a converter's switch node, so it says nothing of a thin track there; route_board does (power_too_thin), by the net's whole current
- a stretch of track thinner than IPC-2221 asks passes where the copper at its ends keeps it within the rise allowed, up to twice its own IPC-2221 current, as a via does (sources in kicad_mcp/calc/copper_heat.py). A pour it ends in is not counted, though it cools it: such a stretch can fail and be fine
- nobody was found who measured such a stretch: what backs it is a driver maker's word and product, the four vias Brooks and Adam measured, and a three-dimensional sum of the board (tests/test_copper_short.py)
- each output of a motor driver is laid out for the whole current of its supply, though a chip with two bridges shares it: the tracks to the motors come out wider than they need be
- a narrow way through a pour is not held to a current: its volts are counted, its warmth isn't. check_copper names each supply net that has a pour (needs, "pour_current"); for ground it only says so in not_checked
- a load that a transistor to ground switches is followed through one transistor and its sense resistor; a net a chip drives (a motor driver's output) is laid wide enough and named as not judged
- a two-pin LED on a three-pad footprint is taken without a word
- with two supplies on a board check_copper asks for their nets in the intent's sources (or for copper.feeds): a connector alone on a net can as well be an output
- place=true on a board with texts printed in the copper: parts go round them, and stand on one only when they find no
  other room; DRC then names the text to move. On KiCad's pic_programmer and sonde demos that happens; both come out
  clean with their parts left in place
- KiCad's interf_u demo (174 nets, two layers) at its own track width of 0.4 mm: route_board had 5 of 164 connections open after 9 minutes, where the original has none. The narrower net class that finish_board's answer suggests (`try`, 0.2 mm tracks) routed all of it with less track than the original, before the router's search was rewritten
- the size finish_board picks is a guess from the parts' area (a third of the board); it tries that and up to a tenth less each way, and grows a board that doesn't route; the shape stays 4 to 3 (options fill, smaller, grow and aspect change all of these). The parts often fit on a fifth less each way (0.8), but then labels lose their room: give size_mm for that
- finish_board uses the top side only unless given sides='both'. It adds copper layers only when asked: with 4, ground on In1 and the supply with the most pads on In2; from 6 on, ground on In1 and the last inner layer, the supply between them; the other supplies as tracks
- auto_place(sides='both') keeps the bigger parts (a size worked out for each board, never under small_part_mm2) on top unless it finds no room there; a coil's height on the other side of a sensor is not looked at, only the distance in the plane
- a crowded two-sided board (parts over 75 % of both sides, 158 parts on 36 x 36 mm) takes 2 to 4 minutes to place and 2 to 10 to route, as the router takes copper up and lays it again for as long as that gains; time_budget_s bounds each search, not the whole; route_board's time_limit_s bounds all of it. Most of its silkscreen labels find no room: the assembly drawing (Fab layer) has them all
- a differential pair laid first keeps its layers and lane, but the router's own figure for its coupling can be low where it leaves a connector with two rows of pins (USB-C); full speed doesn't mind, high speed does: look at diff_pairs in the answer
- which of a crowded board's last few connections the router finds hangs on small things: up to three tries, and the best stands. A small
  change of the plan or the board can leave one open that was closed, or the other way round
- the room between tracks comes from the height over the plane alone (5 % of a signal seen by the neighbour): not from how long two run side by side, how fast their
  edges are, or what the plan says a net carries
- on a board where nothing else is a way a few signals cross the supply's plane (crosses_planes): a signal on the layer next to it then loses its return for that stretch
- finish_board pours ground on the outsides of a two-layer board, and ground and the busiest supply inside from four layers on. A pour for each supply with a stated current widens what tracks can't: examples/flight-controller/make does it by hand
- a ferrite, a sense resistor or a transistor in a supply is taken as a source for ERC's flag without asking what is behind it
- PWR_FLAG: a rail with a usual name (VCC) that nothing feeds is still flagged; the answer's note says so

## A ball grid array and its crowd (examples/fpga-computer)
- a full board (121 balls, 184 parts, 72 x 50 mm, eight layers) takes route_board 15 to 25 minutes. When it stops with a few connections open, going on from there
  with its copper movable (ripup='move', also by itself after each run) may close them. What it can't say is that a layer more is the only way
- differential pairs the board's rules name are not laid first by themselves: lay them alone on the empty board (nets=), then the rest
- check(voltages) and check(signals) can't judge nets that an FPGA, a memory or a card drives: no such model
- under a ball grid with a 0.8 mm pitch a via's hole can cut the edge of a ball's mask opening (0.05 mm clear of the ball, 0.075 mm of opening): order filled and capped vias
- check(copper) holds one via to the current it carries; that a whole supply hangs on that one via, it doesn't say: look at the vias from a converter's output to its plane

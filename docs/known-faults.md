# Known faults, for later

Found by audits. None is known to be worse than `main`. Line numbers may have moved.

1. below_ground judges a connector as a chip: jetson J12, "0 V below the chip's ground 3.3 V" (check_voltages). Likely false failure, older.
2. VBAT on a connector [0, 3.6] feeding an MCU plus a 10k pull-up to a GPIO: "not checked", the hint says to list the pin's net under adc.
3. VIN [0, 12] -> series Schottky -> 10k/10k -> ADC 3.3 V: "not checked", reaches about 5.8 V.
4. Regulator behind a fuse or ferrite: stress fails "no voltage known for VF" although VBUS has a range (main too).
5. i2c_order: messages about pull-ups whose Value it can't read (R0402_4K7_1%): 44 on jetson, 8 on vme-wren.
6. VDD typed passive passes when marked no-connect; ADuM1400's second ground pins too.
7. LMR16020's 0.75 V (6cefa92) read only: look it up on ti.com.
8. Windows CI: Pico SDK on the runner (RP2040 tests), circuit_props through ngspice.dll; then shrink tests/ci_skips.json.
11. Regulator reference values of MP1584, XL4015/4016, AMS1117, LD1117 are from search results: read the datasheets.
12. PWM changed while running: the new shape gets no corners until the old one's next has passed. One slice's mean up to 147 mV of 3.3 V off (165 before), 1.09 V in a 70 Hz -> 81 kHz change; 44.2 too. cosim_spice.py step().
13. A slice ends late (0.26 % on ngspice 42) when an edge falls on its end; at most 3 us.

## From the whole-version audit of 1684ddf (none worse than main)
- a 0 ohm link leaves the net and GND unknown in check_voltages
- stale copper is judged twice, with different tolerances
- set_design_rules gives 0.2 mm hole clearance, FAB_LIMITS 0.28; JLC limits stand in three tables; 1 oz is 0.0347 or 0.035 mm
- value parsing, ground lists and MOSFET handling exist twice
- excluded ERC errors still count (same on main)
- release notes: passed may be None; sublayers is a list; net_lengths raises on unknown nets; "1M" is mega; run_firmware refuses another chip's pin file

## Left out of the connection fixes (0e40d2b)
- router, autoplace and moving a part with its wires pass over a part whose drawing is missing, without naming it
- all other schematic tools go by the Reference field: on a copied sheet (smps-com) "R9" is not found, "R2" gets the first of eight
- sheets used more than once: pins are named by one of the copies
- set_net_class patterns that match no net are not reported
- update_symbol_from_library calls drawings with a name of their own "missing" and does not refresh them
- 14 of 15 stock barrel jacks don't tell their mouth: boards stay "partly checked" until the footprint has a PCB Edge marker

## From the audit of 8bb0474
- a DNP fuse in front of an LED: check_design fails with "led_current -6.06 mA"; the LED is off
- an overloaded LED with a test point or header on its anode net is "not checked"; a bare test point drives nothing
- a package of another board in the same out_dir is replaced without a word
- sch_nets.py (name_net, reconnect_pin; 67, 170, 179, 206, 253) builds connections without the project's own references
- schematic_connections_at on a sheet no project uses mixes its pins with another part's net (jetson usb.kicad_sch)

## From the check of 1f4c803 (GO)
- fab.py _foreign: drop .gbr from the pattern (closes the last way to lose hand-made files: no manifest, <board>-JLCPCB.zip and gerbers/<board>-*.gbr); ignore entries of "files" that are not text
- circuit_props.py:348 reads the intent's loads directly: unfitted parts still count there
- a load given as a number on a rail whose only consumer is unfitted: the message should say so

## Drawings (branch kicad-polish)
- NodeX has 17 overlaps at 3705a66 (mcu 12, analog 2, motor 2, usb_can 1). Likely cause: the placer estimates text width, the check measures it.

## Laying out a board (finish_board, route_board, auto_place)
- widths for a stated current are worked out for outer copper; a track on an inner layer needs about 2.6 times that (IPC-2221), and check_copper is what says so
- a power track can't be wider than the room at the pin it goes to: the 0.45 mm pads of a DRV8833 (HTSSOP-16) leave 0.45 mm, and 1.5 A over 10 C wants 0.53 mm (benchmarks/boards/rover.net). finish_board names such a stretch under power_too_thin and check_copper fails it; 2 oz copper, or copper.temp_rise_c of 13 or more in the intent, settles it
- check_copper says of a short thin stretch how warm it may get with the copper at its ends, and fails it all the same: that is a calculation, and no standard or measurement of one was found. A via passes on the same sum, up to twice its IPC-2221 current: that was measured (Brooks and Adam, Signal Integrity Journal, Nov 2019) and the sum puts all four of their vias warmer than they were
- with two supplies on a board check_copper asks for their nets in the intent's sources (or for copper.feeds): a connector alone on a net can as well be an output
- the size finish_board picks is a guess from the parts' area (a third of the board); it tries that and up to a tenth less each way, and grows a board that doesn't route; the shape stays 4 to 3. The parts often fit on a fifth less each way (0.8), but then labels lose their room: give size_mm for that
- finish_board lays out one side: parts on the top. It adds copper layers only when asked (layers=4): ground on In1, the supply with the most pads on In2, the other supplies as tracks
- a ferrite, a sense resistor or a transistor in a supply is taken as a source for ERC's flag without asking what is behind it
- PWR_FLAG: a rail with a usual name (VCC) that nothing feeds is still flagged; the answer's note says so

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

## Saving
- **A save cut off halfway can lose the design.** `Sch.save` (schematic.py) and most other writes of a design file empty
  the file first and then write it, so a kill, a crash or a full disk in between leaves an empty or half file. Shown with
  `survives_faults` on `Sch.save` ("with the process killed at step 2 of 3, it loads ''") and on `_write_pro`
  (pcb_more.py: net colours; the project file is no longer valid JSON). The branch `storage-layer` writes beside the file
  and then swaps. When it is in, add both to tests/test_survives.py.

  ```python
  from quality import failures as F
  from kicad_mcp.schematic import Sch

  def save(folder, text):
      p = folder / "t.kicad_sch"
      p.touch()
      sch = Sch(str(p)); sch.text = text; sch.save()

  F.survives_faults(save, lambda folder: (folder / "t.kicad_sch").read_text(encoding="utf-8"),
                    lambda rng: ("(kicad_sch (uuid a))", "(kicad_sch (uuid b))"))
  ```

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
- delete_zones, modify_tracks, list_tracks, delete_tracks answer an unknown net with 0 or an empty list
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

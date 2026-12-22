# Test of the combined merge

Tested 0efddd5 (PR 18) with KiCad 10.0.9 on Linux: a freshly built SenseNode, the gamepad, and changed copies of the SenseNode
schematic. The saved NodeX board was left out.

**No wrong pass in the cases below, and no good board failed. Not ready for main: tests fail on Linux and most likely on Windows (see below),
and some of those are wrong answers to a user.**

| Case | Result |
|---|---|
| F15, open CC pins | **Failed**, names both pins |
| F15, I2C without pull-ups, also with nets called SCL1 and SDA1 | "Partly checked", names both lines and what to do |
| F14, good board | "Passed": 9 sections, analog doesn't apply; package written |
| F1 to F9, F13, part number changed | Pass on both boards where they apply (F7 "changed since" on SenseNode only) |
| Track with ground beside it, 2.9 mm | Ground tied by vias: failed, 41 and 34 ohm. Ground tied to nothing: not checked |
| The right track, 1.2 mm; and 2.9 mm with no ground beside it | Passed, 48 and 49 ohm. The first is "not checked" when the ground is tied to nothing |
| 2 V capacitor on the 3.3 V supply | Failed, at the ceramic limit |
| The same on a net called VREG, no intent | Not checked; says which value to give |
| 4 V capacitor on a connector net | Not checked; with a range up to 12 V, also behind 1 kohm: failed |
| 100 ohm resistor on a net given as 0 to 12 V | Failed, 1.44 W |
| Capacitor of type X5R in a field "Dielectric" | Judged as ceramic |
| Capacitors on chip pins: 2.5 V, 10 V, charge pump | Named in the warnings, never judged |
| Values "TBD", "104", "330", "0.1" where a calculation needs them | Not checked, says why |
| 37 unit values | As before |

## Found

1. **A user can't get rid of one "partly checked".** A connector net that goes through a resistor into a capacitor: the
   usual input filter. The tool asks for `nets.SENSE` or `rails.SENSE`. Given either, stress uses it and passes. But voltages and
   worst case then say "SENSE: no DC path to ground or a rail", and nothing the user gives settles that. So a good board
   with such a filter can't reach "passed". A given range on a connector net should be taken as the answer there.
2. **Wording.** Open CC pins read "0.0 resistors (worst case 0.0–0.0 resistors), want 1.0–1.0 resistors". The sentence
   after it is good; it should stand alone.
3. "104" on a plain supply capacitor is not mentioned, since nothing is calculated from it. Fine for now.

## Automatic tests

- **Linux:** will fail too. **Corrected:** we first wrote that we expected it to be clean, from older runs that failed only the wire
  crossings. The supervising session reports four failures here in `test_validation_bugs.py`: the LMR16006 reference
  voltage, swapped I2C lines, placement at an angle and an open supply pin. We did not rerun them.
- **Windows:** those runs also failed 7 tests of firmware and circuit together (`test_cosim_gamepad`). ngspice there asks
  for 372 GB of memory. The repairs (575fd4e, cf84d8b, 2bbda07, b2c6566, a8bb61b) are only on `cpu-and-usb`, not in
  0efddd5. No run of those repairs has finished on Windows yet.
- This is a fault for users too: on Windows, that simulation doesn't work at all.

Not run by us: the full test suite, Windows, F10 to F12.

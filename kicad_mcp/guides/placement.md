# Schematic placement guide

How to lay out a schematic with this server so it reads like one drawn by an experienced engineer.
The tools enforce the hard limits (grid, clearances, text never on anything, orientation,
connectivity). This guide is the judgement on top: where things go and in what order.

## Hard limits (the tools enforce these; don't fight them)

- Parts sit on the 2.54 mm grid; every pin end lands on the 1.27 mm wire grid.
- Part outlines (body plus pin ends) stay at least 2.54 mm apart. Every pin end keeps a free
  2.54 mm lane in front of it, so a wire or power symbol always fits.
- Reference, value and label text never covers a body, a pin, a wire or other text.
- Rotations are 0/90/180/270. Ground symbols point down, supply symbols point up.
- Everything stays inside the sheet frame with a margin.
- Moving a part or text never changes what is connected.

## Order of work

1. **Blocks first.** Split the design into functional blocks (input protection, each regulator,
   MCU, each driver, each interface). Big designs: one hierarchical sheet per block or per
   repeated block (`add_sheet`, reuse a sheet file for identical channels).
2. **Anchor parts.** Place each block's main IC or connector, leaving room around it for its
   support parts (about 15-25 mm on sides that have pins).
3. **Support parts around their anchor** (see the rules below). Place a part next to the pin it
   serves, not where there happens to be space.
4. **Power.** `wire_power` per rail with the pins of one block: nearby pins get wired together
   and share one power symbol. Decoupling banks join the pins they decouple.
5. **Signals.** `route_schematic_nets` for everything that's left. Use labels only between blocks
   that are far apart, or for buses.
6. **Tidy and check.** Tidy text, then run ERC and the style check, and fix what they report.

## Flow

- Signals go left to right: inputs and connectors on the left, outputs and loads on the right.
- The highest voltage is at the top and ground at the bottom. Supply rails enter from above and
  ground leaves downward.
- Power conversion runs left to right too: input, filter, regulator, output caps, load.
- Repeated channels (phases, LEDs, sensor inputs) are drawn the same way each time, side by side
  or in a column, so differences stand out.
- Keep a block's parts together. Leave clear space (~10 mm) between blocks rather than packing
  everything evenly.

## Where support parts go

- **Decoupling cap:** right beside the supply pin it serves, wired to that pin, with its ground
  side wired to the IC's ground pin or to a ground symbol at the cap. Several caps on one IC form
  a parallel bank: supply sides on one wire, ground sides on another, the bank next to the supply
  pins, smallest value closest to the pin. `decouple` does one cap; `wire_power` joins a bank to
  its pins.
- **Bulk / input / output caps** of a regulator: just before its input pin and just after its
  output pin, in the flow direction.
- **Series resistor** (gate, termination, current limit): in line with its pin, continuing
  straight out of it.
- **Pull-up:** above its pin, with the rail on top. **Pull-down:** below, with ground at the bottom.
- **Divider:** a vertical stack, top resistor to the source, bottom to ground, the tap going
  sideways toward what reads it. A filter cap on the tap goes beside the bottom resistor.
- **Crystal:** right next to its two oscillator pins, with its load caps below it, grounds at the
  bottom.
- **LED + resistor:** a short chain from the driving pin or rail, LED pointing down toward ground
  or toward the sinking pin.
- **Bootstrap cap / diode** (gate drivers): between the driver's VB and VS pins, next to the
  driver, the diode coming from the driver's supply.
- **Feedback network** (regulators, op-amps): next to the feedback pin, between the output and
  ground, not stretched across the sheet.
- **Test points, ESD and TVS:** right at the connector or the net they protect.

## Text

- Reference above or right of the part, value below or right, both horizontal.
- Net names should explain the signal (`VBUS_SENSE`, `PWM_A`), not just number it.
- Don't put a label on a net that is already wired, unless it crosses blocks or sheets.

## Quality check before calling it done

- ERC is clean, apart from errors you understand and accept, such as a missing PWR_FLAG on a rail
  fed through a connector (add the flag).
- No decap is more than ~10 mm of wire from its pin.
- No wire runs through a part. Crossings are few, and none of them is next to a junction.
- Render it (`export` with svg/pdf) and look at it: if a block is hard to read, move parts and
  route again.

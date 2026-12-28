# The test bench

A page on this computer where a board's firmware runs and one works it: buttons, knobs, sensors, displays, plots. Which ones
are there depends on the board and the program, and all of them can be moved, changed, joined to something else, or removed.

```bash
python -m kicad_mcp.bench <board folder> <firmware.elf>          # opens the page; pins.json beside the ELF is found by itself
python -m kicad_mcp.bench examples/room-station/board examples/room-station/firmware/out/station.elf
```

Or ask Claude to open a bench: `bench_open` does the same, and `bench` works and changes the page that is open. The page
answers only on this computer (127.0.0.1) and loads nothing from elsewhere.

![The gamepad's bench: the board, its buttons and sticks on the left, what the firmware does on the right](bench/gamepad.png)

Another board and program, another page: [a thermostat with a display](bench/room-station.png),
[the gamepad with its circuit](bench/gamepad-circuit.png), [on a phone](bench/gamepad-phone.png).

## Live and Circuit

- **Live** runs the firmware in its simulator at about the board's own pace, or slower when the computer can't keep up (the
  page says how fast it is). Inputs are ideal: a knob puts its exact volts on the net.
- **Circuit** runs the same firmware beside the board's real circuit in ngspice, from the firmware's reset. Volts and amps
  come from the circuit. It is much slower: the gamepad takes about 20 seconds for each simulated second, a board whose PWM
  drives a motor about three minutes. The page says the pace. Run a stretch, then play it back at any speed. A part without
  a circuit model is listed under Not simulated.

An element that only the circuit can fill, like a rail's voltage, stays empty in Live and says so. The two runs never mix.

## Arranging the page

Press Arrange. Drag an element to move it, its corner to resize it, press it to change its name, what it is joined to, its
range, unit and colour. Add puts a new one on the page, first those that suit this board. Undo and Redo go back and forth.
The first change writes `bench.json` beside the board: plain data, one arrangement for each firmware by its file name.
Suggest arranges the page anew from what the board has and the firmware does.

Claude does the same with `bench(id, elements=[...])`, and `show='elements'`, `'kinds'` or `'joins'` lists what there is:

```python
bench("b1", elements=[{"add": {"kind": "gauge", "title": "Speed", "bind": {"value": "print:usart1/rpm"}, "props": {"max": 3000, "unit": "rpm"}}}])
bench("b1", set={"input:SENSE": {"wave": "sine", "hz": 2, "low": 0, "high": 3}}, run_s=1)
```

An element is joined to an address: `button:SW5`, `input:STICK_X`, `pin:PB8`, `duty:PA6`, `led:D2`, `volts:+5V`, `amps:M1`,
`part:U2/Temperature`, `screen:U3`, `turn:EN1`, `print:usart1/temp` (a number the firmware prints after a name), `var:gain:f32` (a
variable). `kicad_mcp/sim/bench_signals.py` describes them all.

## An element of one's own

A variant of a known one is data. `<board folder>/bench_elements/oven.json`:

```json
{"like": "gauge", "title": "Oven", "props": {"min": 0, "max": 250, "unit": "°C"}}
```

One that draws itself is a file with its description in a comment, then the code. `bench_elements/dial.js`:

```js
/* element {"title": "Dial", "size": [3, 3], "bind": {"value": {"way": "out", "takes": ["number"]}}, "fits": {"pwm": 50}} */
Bench.element("dial", {
  draw(body, me) {
    const w = me.wire("value"), text = Bench.h("b", {});
    body.append(text);
    return { show() { text.textContent = Bench.figure(me.last(w.to), w.is.unit); } };
  },
});
```

`fits` gives points for a role (`stick`, `button`, `sensor`, `pwm`, `motor`, `numbers` ...): with the most points it is chosen by
itself where a board has such a thing. One with the name of a shipped kind replaces it. The shipped ones, in
`kicad_mcp/sim/bench_ui/elements/`, are written the same way. Such a file is code that runs in the page: use only one you trust.

## Not on the page yet

- Matrix keypads, ultrasonic distance sensors (HC-SR04), displays on SPI and seven-segment digits aren't simulated.
- On an ATmega328P or an RP2040 the parts on I2C and SPI aren't simulated, so their sensors and displays don't answer.
- Signals faster than about a millisecond are shown by their share of time high and frequency, not edge by edge.

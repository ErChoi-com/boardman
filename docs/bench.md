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
- **Circuit** runs the same firmware beside the board's real circuit, from the firmware's reset. Volts and amps come from the
  circuit. The circuit is compiled first, which takes some seconds and is kept for the next time; then a second of the gamepad takes
  one to two seconds. The compiled circuit is compared with ngspice over a trial, and the page says how far off it was. The link
  "Use ngspice itself" runs ngspice itself: 15 to 60 seconds for each simulated second of the gamepad, about three minutes for a
  board whose PWM drives a motor. A circuit that can't be compiled runs that way by itself, and the page says why. Run a stretch,
  then play it back at any speed. A part without a circuit model is listed under Not simulated.

An element that only the circuit can fill, like a rail's voltage, stays empty in Live and says so. The two runs never mix.

## Looking inside

"Look inside" opens a second window beside the bench. Press something on the bench, and it shows what that set off, step by step:
the net on the board's own KiCad sheet with its volts, the block of the chip that saw it, the function and source line that read
it, and so on to the lamp or the USB report. Each step names the one it goes back to. Play goes through them slowly; the arrows go
one by one, also while the board runs on.

![A press of A in the inside view: the sheet, the chip and the firmware, with the steps below](bench/inside.png)

Everything on it comes from the run: the simulator tells of every register and variable the firmware touches, the circuit of every
net. What it can't tell, it lists under "What this view can't show". In general:

- **Time.** It is slowed down to be read. Each step says when it really was.
- **Volts** need the circuit (above). In Live a net has only the ideal level of the chip's pin on it.
- **Source lines** need firmware built with `-g` (AVR: `-gdwarf-4`). Without it there are only the functions' names.
- **What changes all the time**, like a counter, is told of a few times and then only counted.
- **"because" and "right after".** "Because" means that the step looked at just what the other one changed. "Right after" means only that
  the same code did it next.
- **ADC readings** are joined to any of the pins that the converter reads, since the simulator doesn't say which channel it was.
- **DMA** transfers aren't told. The RP2040's registers have no names in its simulator, so their offsets show.

It costs time while it is open, measured on one computer: a second of the gamepad took 0.8 s closed and 1.3 s open in Live, 1.3 s and
2.6 s with the circuit; the ATmega328P board took 0.11 s and 0.15 s. Closed, it costs nothing.

### How it is built

`kicad_mcp/sim/inside/` has one kind of event and three small roles. None knows a board, and only the sources know a simulator.

- A **Source** tells events: what changed, where, and which places it looked at. There is one for what goes into and comes out of the
  bench, one for the circuit, and one for each simulator. To add one, put a class into `sources/`.
- The **Recorder** joins the sources into stories by those places.
- A **Pane** says what it draws on (`panes/<name>.py`), and its script (`bench_ui/panes/<name>.js`) draws a step. To add one, put both
  files there; the page asks which there are.

The names and positions come from readers that boardman has anyway: the netlist and the sheets, the pin file or the bench's plan, the
ELF's debug information, and the simulator's own list of its blocks and registers. A chip that runs in one of the simulators needs nothing
more. Another simulator needs a source, and a probe like those in `kicad_mcp/data/inside/`.

## One file to give away

A board as a single HTML file, for someone who has nothing installed: its buttons and sticks, what the computer or a display sees, and the
inside view. It opens from a disk or any web server, on a computer or a phone, and loads nothing.

```bash
python -m kicad_mcp.sim.demo <board folder> <firmware.elf> -o board.html          # build the ELF with -g for the firmware's lines
python -m kicad_mcp.sim.demo examples/gamepad-two-stick/board examples/gamepad-two-stick/firmware/out/gamepad.elf -o docs/demo/gamepad.html
```

[The gamepad's](https://erchoi-com.github.io/boardman/gamepad.html) was made by the second line, in about three minutes. What is in `docs/demo` on main is on the web
(`.github/workflows/pages.yml`), and nothing else of the repository.

The file simulates nothing. The command runs the board in Circuit (in Live where the circuit can't be compiled), works each control once from
rest to each of its places and back, and keeps what happened. The page plays the run of what one does, at the board's own speed, and says that
these are recordings. A stick has 81 places, or as many as `--steps` gives, and goes to the nearest. Each control was worked alone, so holding one
lets go of the one before. The drawings, the sources it shows and the board's names are all in the file: give it only to who may see them.

`tests/test_demo.py` runs the gamepad anew and holds the file against it. After a change to the board or its firmware that test fails until
the file is made again.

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

# A chip as you want it: its config, and blocks of your own

A Nordic chip in the simulation is a config: a file you can read that says what the processor is, how much memory there is, which blocks stand beside it and how each behaves.
boardman's own are `kicad_mcp/data/renode/chips/configs/nrf52840.jsonc`, `nrf52833.jsonc` and `nrf54l15.jsonc`, with what every setting does, its unit and what it may be beside it.

A project can have its own, kept beside its board. It starts from one of those and says only what differs:

```jsonc
{
 "like": "nrf52840",
 "memory": {"ram": {"size": "0x20000"}},       // half the RAM
 "blocks": {
  "temp": {"celsius": 41.5},                   // another figure for one of boardman's models
  "pwm3": null,                                // a block taken out
  "steps": {                                   // a block of your own
   "code": "StepCounter.cs", "at": "0x40030000", "irq": 48,
   "settings": {"step_us": [20, "us", "time between two steps"]},
   "tasks": {"START": "0x000", "STOP": "0x004", "CLEAR": "0x008"},
   "events": {"FULL": "0x100"},
   "shorts": {"0": ["FULL", "CLEAR"]},
   "registers": {
    "COUNT": {"at": "0x504", "access": "r", "what": "steps so far"},
    "LIMIT": {"at": "0x508", "reset": "0xFFFF", "fields": {"LIMIT": [0, 16]}},
   },
  },
 },
}
```

Name it in `chips`, as with a chip of your own in Verilog: `run_firmware(..., chips="pad.jsonc")`, `bench_open(..., chips=...)`, `cosimulate(..., chips=...)` and `export_renode(..., chips=...)`. It takes the place of the
board's microcontroller, and the answer says so under `chip_config`. Nothing is used that isn't named there, as your C# runs on this computer. Without it the chips are as they were.

Start from a file that lists everything a chip has, each setting with its value now, unit and limits, and take the `//` off the lines to change:

```
python3 kicad_mcp/sim/chip_config.py new nrf52840 pad.jsonc
python3 kicad_mcp/sim/chip_config.py check pad.jsonc
```

It is JSON with `//` comments; a comma may follow the last entry; hexadecimal numbers stand in quotes. A config of your own is so far for the three Nordic chips only.

## A block of your own

It is one C# file beside the config. The config gives its registers, tasks, events and shortcuts by name; the file says only what happens. `tests/data/chip_config/StepCounter.cs`, whole but for the
comments:

```csharp
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class StepCounter : NrfBlock
    {
        public StepCounter(IMachine machine, string data, string block) : base(machine, data, block)
        {
            regs.On("START", () => Next(++run));
            regs.On("STOP", () => run++);
            regs.On("CLEAR", () => regs.Reg("COUNT").Value = 0);
        }

        private void Next(int mine)
        {
            regs.After(regs.OptionPs("step_us", 10), () =>
            {
                if(mine != run) return;
                if(++regs.Reg("COUNT").Value >= regs.Reg("LIMIT").Value) regs.Event("FULL");
                Next(mine);
            });
        }

        private int run;
    }
}
```

What `NrfBlock` does by itself: the registers with their reset values and access, a task when 1 is written to it or a link (PPI, DPPI) fires it, an event's flag, its interrupt, its links and
its shortcuts. What you call:

| call | does |
|---|---|
| `regs.On("START", () => ...)` | runs that when the task is started |
| `regs.Event("FULL")` | the event happens: flag, interrupt, links, shortcuts |
| `regs.Reg("LIMIT").Value` | a register's value, read or set |
| `regs.Field("LIMIT", "LIMIT")` | a field of a register |
| `regs.OptionPs("step_us", 10)`, `regs.Option("gain", 1)` | a figure from the config's `settings`, a time in microseconds or a plain number, and what it is without one |
| `regs.After(time, () => ...)` | runs that later; time as `OptionPs` gives it |

More is in `kicad_mcp/data/renode/BoardmanNrf.cs`, and boardman's own blocks beside it (`BoardmanNrfTemp.cs` is a short one) are written the same way.

`"code"` in a block that the chip has puts your file in place of boardman's, with the registers that are there: `"temp": {"code": "MyThermometer.cs"}`. Where boardman itself uses a block (a voltage
on an ADC pin, text on a UART, the radio with a second device), build your class on the model it replaces, for instance `: BoardmanNrfSaadc`; otherwise that use is gone and the answer is the
one for a chip without such a block. `"class"` says which class, where a file has several, and `"arguments"` gives what its constructor takes besides the three above.

## What it says when something is wrong

Each is said before the firmware runs, with the place in the file:

| wrong | said |
|---|---|
| the file isn't there | `pad.jsonc: blocks.steps.code: there is no /home/me/pad/StepCounter.cs` |
| it doesn't compile | `StepCounter.cs: doesn't compile. StepCounter.cs, line 11: ; expected` |
| a name that the config hasn't got | `pad.jsonc: blocks.steps: StepCounter.cs uses the task 'STOPP', which this block hasn't got (is 'STOP' meant?); it has START, STOP, CLEAR` |
| a setting that there isn't | `pad.jsonc: blocks.temp: there is no setting 'celcius' (is 'celsius' meant?); BoardmanNrfTemp has us, celsius` |
| a value out of its limits | `pad.jsonc: blocks.temp.celsius (how warm the chip is, in degrees C): 900 isn't possible: -40 to 125` |
| two blocks at one address | `pad.jsonc: blocks.steps.at: 0x4000c000 is temp's: choose another address, or take that block out with null` |

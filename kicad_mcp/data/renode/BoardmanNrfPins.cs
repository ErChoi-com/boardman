//
// Pins and what drives or reads them directly on Nordic's nRF52 and nRF53 chips: GPIO with SENSE, GPIOTE, SAADC and PWM. Registers by name, as in BoardmanNrf.cs.
// Product specification nRF52840 v1.11, chapters GPIO, GPIOTE, SAADC and PWM.
//
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Runtime.CompilerServices;

using Newtonsoft.Json.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Core.Structure;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.GPIOPort;
using Antmicro.Renode.Peripherals.Miscellaneous;
using Antmicro.Renode.Peripherals.SPI;
using Antmicro.Renode.Peripherals.I2C;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // All pins of one chip, numbered 32 * port + pin. A pin's level comes from whoever drives it: the chip, something outside, or its pull resistor.
    public sealed class NrfPins
    {
        public static NrfPins Of(NrfChip chip) => (NrfPins)(chip.Pins ??= new NrfPins { chip = chip });

        public const int Count = 96;

        // a block takes a pin over from the GPIO registers (GPIOTE, PWM, a serial block), or gives it back with null
        // level null: an input, whatever DIR says
        public void Take(int pin, object owner, bool? level = false)
        {
            owners[pin] = owner;
            driven[pin] = level;
            Settle(pin);
        }

        public void Release(int pin, object owner)
        {
            if(owners[pin] == owner)
            {
                Take(pin, null);
            }
        }

        public void Drive(int pin, object owner, bool level)
        {
            if(owners[pin] == owner && driven[pin] != level)
            {
                driven[pin] = level;
                Settle(pin);
            }
        }

        public void Outside(int pin, bool? level)
        {
            outside[pin] = level;
            Settle(pin);
        }

        // a pull-up or pull-down on the board; the chip's own goes before it
        public void Resistor(int pin, bool? to)
        {
            resistor[pin] = to;
            Settle(pin);
        }

        // ------------------------------------------------------------------ how a pin moved since the last look: its frequency and share of time high, over whole periods
        private void Moved(int pin, bool now)
        {
            if(now)
            {
                if(rises[pin]++ == 0)
                {
                    firstRise[pin] = chip.Now;
                    high[pin] = 0;
                }
                lastRise[pin] = chip.Now;
                highThen[pin] = high[pin];
            }
            else if(rises[pin] > 0)
            {
                high[pin] += chip.Now - Math.Max(lastRise[pin], firstRise[pin]);
            }
        }

        // {"P0.13": {"oe": true, "mode": "af", "pull": "up", "level": 1, "hz": 1000.0, "duty": 0.25, "timer": "pwm0"}}; counting starts again
        public string States(string[] names)
        {
            var all = new JObject();
            foreach(var name in names)
            {
                var pin = Number(name);
                var port = ports[pin / 32];
                var block = owners[pin] is BoardmanNrfPwm pwm ? pwm.Name : null;
                var d = new JObject { ["oe"] = Output(pin) != null, ["level"] = level[pin] ? 1 : 0 };
                d["mode"] = owners[pin] != null ? "af" : port.IsOutput(pin % 32) ? "out" : "in";
                d["pull"] = port.Pull(pin % 32) is bool up ? (up ? "up" : "down") : null;
                if(block != null)
                {
                    d["timer"] = block;
                }
                if((owners[pin] as BoardmanNrfPwm)?.Wave(pin) is (double hz, double duty))
                {
                    d["duty"] = Math.Round(duty, 6);
                    if(duty > 0 && duty < 1)
                    {
                        d["hz"] = Math.Round(hz, 3);
                    }
                }
                else if(rises[pin] > 1)
                {
                    var span = lastRise[pin] - firstRise[pin];
                    d["hz"] = Math.Round((rises[pin] - 1) * 1e12 / span, 3);
                    d["duty"] = Math.Round((double)highThen[pin] / span, 6);
                    last[pin] = d;
                }
                else if(rises[pin] == 1 && last[pin] != null)
                {
                    d["hz"] = last[pin]["hz"];              // slower than one look: as it was
                    d["duty"] = last[pin]["duty"];
                }
                else
                {
                    last[pin] = null;
                }
                rises[pin] = 0;
                all[name] = d;
            }
            return all.ToString(Newtonsoft.Json.Formatting.None);
        }

        // one pin for a circuit beside the chip: whether the chip drives it, its pull (1 up, 2 down), its level, and the hertz and share of time high of a PWM, else 0 and -1
        public double[] State(int pin)
        {
            var output = Output(pin);
            var pull = ports[pin / 32].Pull(pin % 32);
            var wave = (owners[pin] as BoardmanNrfPwm)?.Wave(pin);
            return new[] { output != null ? 1 : 0, pull == true ? 1 : pull == false ? 2 : 0, output == true ? 1 : 0, wave?.Hz ?? 0, output != null && wave != null ? wave.Value.Duty : -1 };
        }

        private NrfChip chip;
        private readonly int[] rises = new int[Count];
        private readonly ulong[] firstRise = new ulong[Count], lastRise = new ulong[Count], high = new ulong[Count], highThen = new ulong[Count];
        private readonly JObject[] last = new JObject[Count];
        private readonly bool?[] resistor = new bool?[Count];

        public void Settle(int pin)
        {
            var port = ports[pin / 32];
            if(port == null || busy[pin])
            {
                return;
            }
            var output = Output(pin);
            var now = output ?? outside[pin] ?? Across(pin, Output) ?? port.Pull(pin % 32) ?? resistor[pin] ?? Across(pin, p => ports[p / 32]?.Pull(p % 32)) ?? false;
            var said = output ?? outside[pin] ?? port.Pull(pin % 32);
            var tell = wires[pin] != null && said != told[pin];
            told[pin] = said;
            if(output != null)
            {
                port.Show(pin % 32, output.Value);
            }
            if(now == level[pin])
            {
                port.Sense();
                if(tell)
                {
                    Pass(pin);
                }
                return;
            }
            Moved(pin, now);
            level[pin] = now;
            busy[pin] = true;
            port.Sense();
            Changed?.Invoke(pin, now);
            busy[pin] = false;
            if(tell)
            {
                Pass(pin);
            }
        }

        // ------------------------------------------------------------------ wires from one pin of the chip to another, as on a test bench
        public void Wire(int a, int b)
        {
            (wires[a] ??= new List<int>()).Add(b);
            (wires[b] ??= new List<int>()).Add(a);
            Settle(a);
            Settle(b);
        }

        public bool Wired(int a, int b) => a >= 0 && b >= 0 && (a == b || (wires[a]?.Contains(b) ?? false));

        private bool? Across(int pin, Func<int, bool?> what)
        {
            bool? v = null;
            foreach(var p in wires[pin] ?? none)
            {
                v = what(p) ?? v;
            }
            return v;
        }

        private void Pass(int pin)
        {
            foreach(var p in wires[pin])
            {
                Settle(p);
            }
        }

        // a character that a UART has sent on a pin; whoever listens on a pin with the same signal takes it
        public Action<int, byte, double> Character;

        private static readonly List<int> none = new List<int>();
        private readonly List<int>[] wires = new List<int>[Count];
        private readonly bool?[] told = new bool?[Count];

        // what the chip itself puts on the pin; null: nothing
        public bool? Output(int pin)
        {
            var port = ports[pin / 32];
            if(port == null || (owners[pin] == null && !port.IsOutput(pin % 32)))
            {
                return null;
            }
            var v = owners[pin] != null ? driven[pin] : port.Out(pin % 32);
            return v != null && port.Drives(pin % 32, v.Value) ? v : null;
        }

        public bool Register(int pin) => ports[pin / 32]?.Out(pin % 32) ?? false;
        public bool Level(int pin) => level[pin];
        public bool? OutsideLevel(int pin) => outside[pin];

        // a PSEL register: -1 when not connected
        public static int Number(string name) => 32 * int.Parse(name.Substring(1).Split('.')[0]) + int.Parse(name.Split('.')[1]);      // P1.03

        public readonly List<BoardmanNrfWires> Wires = new List<BoardmanNrfWires>();

        public static int Number(NrfReg psel) => (psel.Value & 0x80000000) != 0 ? -1 : (int)(psel.Value & 0x7F);

        public event Action<int, bool> Changed;
        public Action<int> Detected;            // DETECT of this port rose
        public readonly BoardmanNrfGpio[] ports = new BoardmanNrfGpio[Count / 32];
        private readonly object[] owners = new object[Count];
        private readonly bool?[] driven = new bool?[Count];
        private readonly bool?[] outside = new bool?[Count];
        private readonly bool[] level = new bool[Count];
        private readonly bool[] busy = new bool[Count];
    }

    public class BoardmanNrfGpiote : NrfBlock
    {
        public BoardmanNrfGpiote(IMachine machine, string data, string block = "GPIOTE") : base(machine, data, block)
        {
            pins = NrfPins.Of(chip);
            n = Enumerable.Range(0, 64).TakeWhile(i => regs.Has($"CONFIG{i}")).Count();
            held = Enumerable.Repeat(-1, n).ToArray();
            level = new bool[n];
            before = new bool[n];
            tasks = new bool[n];
            since = new ulong[n];
            for(var i = 0; i < n; i++)
            {
                var j = i;
                regs.Reg($"CONFIG{i}").OnWrite = (_, __) => Configure(j);
                // several tasks of one channel at once: OUT wins over CLR, CLR over SET, so they run in the other order
                regs.On($"SET{i}", () => Put(j, true), 0);
                regs.On($"CLR{i}", () => Put(j, false), 1);
                regs.On($"OUT{i}", () =>
                {
                    var how = Of(j, "POLARITY");
                    var was = since[j] == chip.Now ? before[j] : level[j];
                    Put(j, how == 0 ? was : how == 1 || (how == 3 && !was));
                }, 2);
            }
            pins.Changed += (pin, now) =>
            {
                for(var i = 0; i < n; i++)
                {
                    var how = Of(i, "POLARITY");
                    if(Of(i, "MODE") == 1 && Pin(i) == pin && (how == 3 || (how == 1 && now) || (how == 2 && !now)))
                    {
                        regs.Event($"IN{i}");
                    }
                }
            };
            var ports = (regs.Options["ports"] as JArray)?.Select(p => (int)p).ToArray();      // null: all of them
            pins.Detected += port =>
            {
                if(ports != null && !ports.Contains(port))
                {
                    return;
                }
                if(chip.WakeUp != null)
                {
                    chip.WakeUp();
                }
                else
                {
                    regs.Event("PORT");
                }
            };
        }

        public override void Reset()
        {
            base.Reset();
            for(var i = 0; i < n; i++)
            {
                Configure(i);
            }
        }

        private void Configure(int i)
        {
            var mode = Of(i, "MODE");
            var pin = mode == 1 || mode == 3 ? Pin(i) : -1;
            if(held[i] >= 0 && held[i] != pin)
            {
                pins.Release(held[i], regs.Reg($"CONFIG{i}"));
            }
            if(mode == 1)
            {
                pins.Take(pin, regs.Reg($"CONFIG{i}"), null);
            }
            else if(pin >= 0 && (held[i] != pin || tasks[i] != (mode == 3)))
            {
                level[i] = Of(i, "OUTINIT") != 0;
                pins.Take(pin, regs.Reg($"CONFIG{i}"), level[i]);
            }
            held[i] = pin;
            tasks[i] = mode == 3;
        }

        private void Put(int i, bool to)
        {
            if(held[i] >= 0 && tasks[i])
            {
                if(since[i] != chip.Now)
                {
                    since[i] = chip.Now;
                    before[i] = level[i];
                }
                level[i] = to;
                pins.Drive(held[i], regs.Reg($"CONFIG{i}"), to);
            }
        }

        private int Pin(int i) => (int)(Of(i, "PSEL") + 32 * Of(i, "PORT"));

        private uint Of(int i, string field) => regs.Reg($"CONFIG{i}").Fields.TryGetValue(field, out var f) ? f.Value : 0;

        private readonly int n;
        private readonly int[] held;
        private readonly bool[] level, before, tasks;
        private readonly ulong[] since;
        private readonly NrfPins pins;
    }

    // Results come from volts: what SetPinVolts says, else the level of the pin.
    public class BoardmanNrfSaadc : NrfBlock
    {
        public BoardmanNrfSaadc(IMachine machine, string data, string block = "SAADC") : base(machine, data, block)
        {
            this.machine = machine;
            pins = NrfPins.Of(chip);
            analog = regs.Options["pins"].Select(p => (int)p).ToArray();
            regs.On("START", () =>
            {
                if(!On)
                {
                    return;
                }
                at = regs.Reg("RESULT.PTR").Value;
                room = (int)regs.Reg("RESULT.MAXCNT").Value;
                count = 0;
                regs.Reg("RESULT.AMOUNT").Value = 0;
                started = true;
                regs.After(NrfChip.Tick16M, () => regs.Event("STARTED"));
            });
            regs.On("SAMPLE", () =>
            {
                if(On)
                {
                    Sample();
                    if(regs.Field("SAMPLERATE", "MODE").On && !ticking)
                    {
                        ticking = true;
                        Tick(run);
                    }
                }
            });
            regs.On("STOP", () =>
            {
                var open = started;
                Abort();
                regs.After(NrfChip.Tick16M, () =>
                {
                    if(open)
                    {
                        regs.Event("END");                          // the results so far are in RAM, AMOUNT says how many
                    }
                    regs.Event("STOPPED");
                });
            });
            regs.On("CALIBRATEOFFSET", () =>
            {
                if(On)
                {
                    regs.After(regs.OptionPs("calibrate_us", 100), () => regs.Event("CALIBRATEDONE"));
                }
            });
            regs.Reg("STATUS").OnRead = () => converting ? 1u : 0;
            regs.Reg("ENABLE").OnWrite = (_, v) =>
            {
                if(v == 0)
                {
                    Abort();
                }
            };
        }

        private void Abort()
        {
            run++;
            started = converting = ticking = false;
            held.Clear();
            waiting = 0;
        }

        private void Tick(int mine)
        {
            regs.After(regs.Field("SAMPLERATE", "CC").Value * NrfChip.Tick16M, () =>
            {
                if(mine == run)
                {
                    Sample();
                    Tick(mine);
                }
            });
        }

        private void Sample()
        {
            if(converting)
            {
                if(waiting++ == 0)
                {
                    this.Log(LogLevel.Warning, "SAADC: SAMPLE comes faster than the channels can be converted");
                }
                return;
            }
            var list = Enumerable.Range(0, 8).Where(i => regs.Has($"CH{i}.PSELP") && regs.Reg($"CH{i}.PSELP").Value != 0).ToArray();
            if(list.Length == 0)
            {
                return;
            }
            converting = true;
            Convert(list, 0, run);
        }

        // the channels one after another, lowest first; each takes its acquisition time and the conversion
        private void Convert(int[] list, int i, int mine)
        {
            if(i == list.Length)
            {
                converting = false;
                if(waiting > 0)
                {
                    waiting = 0;
                    Sample();
                }
                return;
            }
            var ch = list[i];
            var more = 1 << (int)regs.Reg("OVERSAMPLE").Value;
            var burst = more > 1 && Of(ch, "BURST") != 0;
            var us = new[] { 3, 5, 10, 15, 20, 40, 40, 40 }[Of(ch, "TACQ")] + regs.Option("convert_us", 2);
            var left = burst ? more : 1;
            void One()
            {
                regs.After((ulong)(us * NrfChip.Us), () =>
                {
                    if(mine != run)
                    {
                        return;
                    }
                    regs.Event("DONE");
                    held.TryGetValue(ch, out var sum);
                    held[ch] = sum = (sum.Sum + Value(ch), sum.N + 1);
                    if(sum.N >= more)
                    {
                        held.Remove(ch);
                        Result(ch, (int)Math.Floor(sum.Sum / sum.N + 1e-9));
                    }
                    if(mine != run)
                    {
                        return;
                    }
                    if(--left > 0)
                    {
                        One();
                    }
                    else
                    {
                        Convert(list, i + 1, mine);
                    }
                });
            }
            One();
        }

        private void Result(int ch, int value)
        {
            regs.Event("RESULTDONE");
            if(value >= (short)regs.Reg($"CH{ch}.LIMIT").Fields["HIGH"].Value)
            {
                regs.Event($"CH{ch}.LIMITH");
            }
            if(value <= (short)regs.Reg($"CH{ch}.LIMIT").Fields["LOW"].Value)
            {
                regs.Event($"CH{ch}.LIMITL");
            }
            if(!started || count >= room)
            {
                return;
            }
            machine.SystemBus.WriteWord(at + 2 * (ulong)count, (ushort)value);
            regs.Reg("RESULT.AMOUNT").Value = (uint)++count;
            if(count == room)
            {
                started = false;
                regs.Event("END");
            }
        }

        // the exact figure in steps, not yet rounded, cut to the range
        private double Value(int ch)
        {
            var differential = Of(ch, "MODE") != 0;
            var gain = new[] { 1.0 / 6, 1.0 / 5, 1.0 / 4, 1.0 / 3, 1.0 / 2, 1, 2, 4 }[Of(ch, "GAIN")];
            var reference = Of(ch, "REFSEL") == 0 ? regs.Option("reference_v", 0.6) : Supply / 4;
            var bits = new[] { 8, 10, 12, 14, 14, 14, 14, 14 }[regs.Reg("RESOLUTION").Value];
            var v = Volts(ch, regs.Reg($"CH{ch}.PSELP").Value, Of(ch, "RESP")) - (differential ? Volts(ch, regs.Reg($"CH{ch}.PSELN").Value, Of(ch, "RESN")) : 0);
            var x = v * gain / reference * (1 << (differential ? bits - 1 : bits));
            return differential ? Math.Clamp(x, -(1 << (bits - 1)), (1 << (bits - 1)) - 1) : Math.Clamp(x, 0, (1 << bits) - 1);
        }

        private double Volts(int ch, uint input, uint ladder)
        {
            if(input >= 1 && input <= analog.Length)
            {
                var pin = analog[input - 1];
                if(volts.TryGetValue(pin, out var v))
                {
                    return Math.Clamp(v, 0, Supply);
                }
                if(pins.OutsideLevel(pin) != null || pins.Output(pin) != null)
                {
                    return pins.Level(pin) ? Supply : 0;
                }
                if(ladder != 0)
                {
                    return new[] { 0, 0, Supply, Supply / 2 }[ladder];
                }
                if(told.Add(pin))
                {
                    this.Log(LogLevel.Warning, "SAADC reads P{0}.{1:00}, which nothing drives: 0 V", pin / 32, pin % 32);
                }
                return 0;
            }
            switch(input)
            {
                case 9:
                    return Supply;
                case 0xD:
                    return SupplyHigh / 5;
                default:
                    return 0;
            }
        }

        private uint Of(int ch, string field) => regs.Reg($"CH{ch}.CONFIG").Fields[field].Value;
        private bool On => regs.Reg("ENABLE").Value != 0;

        public void SetPinVolts(int pin, double v)
        {
            volts[pin] = v;
            // a digital input sees it too: high from 0.7 VDD, low to 0.3 VDD, between them as it was
            if(v >= 0.7 * Supply || v <= 0.3 * Supply)
            {
                pins.Outside(pin, v >= 0.7 * Supply);
            }
        }

        // a simulated circuit may ring a little below ground
        public double Supply { get => supply; set => supply = Math.Max(0, value); }
        public double SupplyHigh { get => supplyHigh; set => supplyHigh = Math.Max(0, value); }

        private double supply = 3.0, supplyHigh = 3.0;

        public override void Reset()
        {
            base.Reset();
            Abort();
            count = room = 0;
        }

        private bool started, converting, ticking;
        private uint at;
        private int room, count, run, waiting;
        private readonly int[] analog;
        private readonly Dictionary<int, (double Sum, int N)> held = new Dictionary<int, (double, int)>();
        private readonly Dictionary<int, double> volts = new Dictionary<int, double>();
        private readonly HashSet<int> told = new HashSet<int>();
        private readonly NrfPins pins;
        private readonly IMachine machine;
    }

    public class BoardmanNrfPwm : NrfBlock
    {
        public BoardmanNrfPwm(IMachine machine, string data, string block) : base(machine, data, block)
        {
            Name = block.ToLowerInvariant();
            this.machine = machine;
            pins = NrfPins.Of(chip);
            for(var s = 0; s < 2; s++)
            {
                var j = s;
                regs.On($"SEQSTART{s}", () => Begin(j));
            }
            regs.On("STOP", () =>
            {
                if(state == State.Off)
                {
                    regs.After(NrfChip.Tick16M, () => regs.Event("STOPPED"));
                }
                else
                {
                    stopping = true;                   // at the end of this period
                    next = -1;
                }
            }, 1);
            regs.On("NEXTSTEP", () =>
            {
                if(state == State.Playing && ByTask)
                {
                    step = true;
                }
            });
            regs.Reg("ENABLE").OnWrite = (_, __) => Wire();
            for(var c = 0; c < 4; c++)
            {
                regs.Reg($"PSEL.OUT{c}").OnWrite = (_, __) => Wire();
            }
        }

        public string Name { get; }

        // what it puts on a pin: hertz and share of time high, as the values of this period have it; null: nothing that moves
        public (double Hz, double Duty)? Wave(int pin)
        {
            var c = Array.IndexOf(wired, pin);
            if(c < 0 || state == State.Off)
            {
                return null;
            }
            var share = Math.Min((double)(compare[c] & 0x7FFF) / top, 1);
            var hz = 16e6 / (1 << (int)regs.Reg("PRESCALER").Value) / top / (regs.Reg("MODE").Value != 0 ? 2 : 1);
            return (hz, (compare[c] & 0x8000) != 0 ? share : 1 - share);
        }

        public override void Reset()
        {
            base.Reset();
            run++;
            state = State.Off;
            stopping = step = false;
            next = -1;
            Wire();
        }

        // ------------------------------------------------------------------ sequences
        private void Begin(int s)
        {
            if(regs.Reg("ENABLE").Value == 0)
            {
                return;
            }
            stopping = false;
            loops = (int)regs.Reg("LOOP").Value;
            if(state == State.Off)
            {
                state = State.Holding;
                next = s;
                run++;
                Period(run);
            }
            else
            {
                next = s;                              // the period that runs is finished first
            }
        }

        private void Load(int s)
        {
            sequence = s;
            at = regs.Reg($"SEQ{s}.PTR").Value;
            steps = (int)regs.Reg($"SEQ{s}.CNT").Value / Width;
            position = 0;
            state = State.Playing;
            left = 0;
            tail = -1;
            regs.Event($"SEQSTARTED{s}");
        }

        // one period of the counter: first what changes at its start, then the edges, then its end
        private void Period(int mine)
        {
            if(next >= 0)
            {
                Load(next);
                next = -1;
            }
            if(state == State.Playing)
            {
                Advance();
            }
            top = decoder == 3 && shape > 0 ? shape : (int)regs.Reg("COUNTERTOP").Value;
            top = Math.Max(top, 1);
            var tick = NrfChip.Tick16M << (int)regs.Reg("PRESCALER").Value;
            var updown = regs.Reg("MODE").Value != 0;
            var length = (ulong)top * (updown ? 2u : 1u);
            var edges = new SortedSet<ulong>();
            for(var c = 0; c < 4; c++)
            {
                var cmp = (ulong)(compare[c] & 0x7FFF);
                Put(c, High(c, 0, updown, length));
                if(cmp > 0 && cmp < (ulong)top)
                {
                    edges.Add(cmp);
                    if(updown)
                    {
                        edges.Add(length - cmp);
                    }
                }
            }
            var start = chip.Now;
            foreach(var e in edges)
            {
                regs.At(start + e * tick, () =>
                {
                    if(mine == run)
                    {
                        for(var c = 0; c < 4; c++)
                        {
                            Put(c, High(c, e, updown, length));
                        }
                    }
                });
            }
            regs.At(start + length * tick, () =>
            {
                if(mine != run)
                {
                    return;
                }
                regs.Event("PWMPERIODEND");
                EndOfPeriod();
                if(mine != run)
                {
                    return;
                }
                if(stopping)
                {
                    stopping = false;
                    state = State.Off;
                    run++;
                    for(var c = 0; c < 4; c++)
                    {
                        Idle(c);
                    }
                    regs.Event("STOPPED");
                    return;
                }
                Period(mine);
            });
        }

        // polarity bit 0: low until the compare value, then high (first edge rising); 1: high first. Up and down mirrors it.
        private bool High(int c, ulong count, bool updown, ulong length)
        {
            var cmp = (ulong)(compare[c] & 0x7FFF);
            var x = updown && count >= length / 2 ? length - count : count;
            var beyond = updown && count >= length / 2 ? x > cmp : x >= cmp;
            return (compare[c] & 0x8000) != 0 ? !beyond : beyond && cmp < (ulong)top;
        }

        private bool ByTask => regs.Field("DECODER", "MODE").On;
        private int Width => new[] { 1, 2, 4, 4 }[decoder = (int)regs.Field("DECODER", "LOAD").Value];

        // at the start of a period while a sequence plays: the next value, or the same again
        private void Advance()
        {
            if(tail >= 0)
            {
                return;
            }
            if(position == 0 && left == 0)
            {
                Take();
                return;
            }
            if(ByTask ? step : left <= 0)
            {
                Take();
            }
        }

        private void Take()
        {
            step = false;
            if(position >= steps)
            {
                return;
            }
            var w = Width;
            var v = Enumerable.Range(0, w).Select(i => machine.SystemBus.ReadWord(at + 2 * (ulong)(position * w + i))).ToArray();
            for(var c = 0; c < 4; c++)
            {
                compare[c] = w == 1 ? v[0] : w == 2 ? v[c / 2] : decoder == 3 && c == 3 ? (ushort)0 : v[c];
            }
            shape = decoder == 3 ? v[3] & 0x7FFF : 0;
            position++;
            left = (int)regs.Reg($"SEQ{sequence}.REFRESH").Value + 1;
            if(position == steps)
            {
                regs.Event($"SEQEND{sequence}");           // the last value has begun
            }
        }

        private void EndOfPeriod()
        {
            if(state != State.Playing)
            {
                return;
            }
            if(tail > 0)
            {
                if(--tail == 0)
                {
                    Finished();
                }
                return;
            }
            left--;
            if(position < steps || (!ByTask && left > 0) || (ByTask && !step && steps > 1 && position < steps))
            {
                return;
            }
            tail = (int)regs.Reg($"SEQ{sequence}.ENDDELAY").Value;
            if(tail == 0)
            {
                Finished();
            }
        }

        private void Finished()
        {
            var s = sequence;
            state = State.Holding;                     // the last value goes on
            if(stopping || next >= 0 || loops == 0)
            {
                return;
            }
            if(s == 0)
            {
                next = 1;
            }
            else if(--loops > 0)
            {
                next = 0;
            }
            else
            {
                regs.Event("LOOPSDONE");
            }
        }

        // ------------------------------------------------------------------ pins
        private void Wire()
        {
            for(var c = 0; c < 4; c++)
            {
                var pin = regs.Reg("ENABLE").Value != 0 ? NrfPins.Number(regs.Reg($"PSEL.OUT{c}")) : -1;
                if(pin != wired[c])
                {
                    if(wired[c] >= 0)
                    {
                        pins.Release(wired[c], this);
                    }
                    wired[c] = pin;
                    if(pin >= 0)
                    {
                        pins.Take(pin, this, pins.Register(pin));
                    }
                }
            }
        }

        private void Put(int c, bool level)
        {
            if(wired[c] >= 0)
            {
                pins.Drive(wired[c], this, level);
            }
        }

        // stopped: the level in GPIO's OUT register
        private void Idle(int c)
        {
            if(wired[c] >= 0)
            {
                pins.Drive(wired[c], this, pins.Register(wired[c]));
            }
        }

        private enum State
        {
            Off,
            Playing,
            Holding,
        }

        private State state;
        private bool stopping, step;
        private int next = -1, loops, sequence, steps, position, left, tail = -1, top, decoder, shape, run;
        private uint at;
        private readonly ushort[] compare = new ushort[4];
        private readonly int[] wired = { -1, -1, -1, -1 };
        private readonly NrfPins pins;
        private readonly IMachine machine;
    }
}

namespace Antmicro.Renode.Peripherals.GPIOPort
{
    // One port. Its registers begin at 0x500; `first` is its first pin's number.
    [AllowedTranslations(AllowedTranslation.ByteToDoubleWord | AllowedTranslation.WordToDoubleWord)]
    public class BoardmanNrfGpio : BaseGPIOPort, IDoubleWordPeripheral, IKnownSize
    {
        public BoardmanNrfGpio(IMachine machine, string data, string block, int port = 0) : base(machine, 32)
        {
            regs = new NrfRegs(machine, this, data, block, new GPIO[0], false);
            chip = regs.Chip;
            pins = NrfPins.Of(chip);
            pins.ports[port] = this;
            first = 32 * port;
            start = (long)regs.Option("start", 0x500);
            output = regs.Reg("OUT");
            direction = regs.Reg("DIR");
            latch = regs.Reg("LATCH");
            cnf = Enumerable.Range(0, 32).Select(i => regs.Reg($"PIN_CNF{i}")).ToArray();
            output.OnWrite = (old, now) => Settle(old ^ now);
            regs.Reg("OUTSET").OnRead = regs.Reg("OUTCLR").OnRead = () => output.Value;
            regs.Reg("OUTSET").OnWrite = (_, v) => Outputs(output.Value | v);
            regs.Reg("OUTCLR").OnWrite = (_, v) => Outputs(output.Value & ~v);
            direction.OnWrite = (_, v) => Directions(v);
            regs.Reg("DIRSET").OnRead = regs.Reg("DIRCLR").OnRead = () => direction.Value;
            regs.Reg("DIRSET").OnWrite = (_, v) => Directions(direction.Value | v);
            regs.Reg("DIRCLR").OnWrite = (_, v) => Directions(direction.Value & ~v);
            regs.Reg("IN").OnRead = () =>
            {
                uint v = 0;
                for(var i = 0; i < 32; i++)
                {
                    if(Hears(i) && pins.Level(first + i))
                    {
                        v |= 1u << i;
                    }
                }
                return v;
            };
            for(var i = 0; i < 32; i++)
            {
                var j = i;
                cnf[i].OnWrite = (_, v) =>
                {
                    direction.Value = (direction.Value & ~(1u << j)) | (v & 1) << j;
                    pins.Settle(first + j);
                };
            }
            latch.OnWrite = (old, v) =>
            {
                latch.Value = (old & ~v) | sensed;          // writing 1 clears, unless the pin still says so
                if(ByLatch)
                {
                    detect = false;                         // what is left gives a new edge
                }
                Detect();
            };
            regs.Reg("DETECTMODE").OnWrite = (_, __) => Detect();
            var others = chip.WakesAlready;
            chip.WakesAlready = () => detect || (others != null && others());
        }

        public uint ReadDoubleWord(long offset) => regs.Read(offset + start);
        public void WriteDoubleWord(long offset, uint value) => regs.Write(offset + start, value);

        public override void OnGPIO(int number, bool value)
        {
            base.OnGPIO(number, value);
            pins.Outside(first + number, value);
        }

        // a wire between two pins of the chip: gpio0 Wire 33 34 joins P1.01 and P1.02
        public void Wire(int a, int b) => pins.Wire(a, b);

        // "up", "down" or anything else for none: a resistor on the board
        public void Resistor(int number, string to) => pins.Resistor(first + number, to == "up" ? true : to == "down" ? false : (bool?)null);

        // every pin named ("P0.13 P1.02"), of any port: see NrfPins.States
        public NrfPins Pins => pins;

        public string States(string names) => pins.States(names.Split(' '));

        public double[] State(int number) => pins.State(first + number);

        // nothing outside drives the pin any more
        public void Float(int number)
        {
            pins.Outside(first + number, null);
        }

        private void Outputs(uint v)
        {
            var old = output.Value;
            output.Value = v;
            Settle(old ^ v);
        }

        private void Directions(uint v)
        {
            var old = direction.Value;
            direction.Value = v;
            for(var i = 0; i < 32; i++)
            {
                cnf[i].Value = (cnf[i].Value & ~1u) | (v >> i & 1);
            }
            Settle(old ^ v);
        }

        private void Settle(uint which)
        {
            for(var i = 0; which != 0; i++, which >>= 1)
            {
                if((which & 1) != 0)
                {
                    pins.Settle(first + i);
                }
            }
        }

        public bool IsOutput(int i) => (direction.Value >> i & 1) != 0;
        public bool Out(int i) => (output.Value >> i & 1) != 0;
        public bool? Pull(int i) => (cnf[i].Value >> 2 & 3) == 3 ? true : (cnf[i].Value >> 2 & 3) == 1 ? false : (bool?)null;

        // DRIVE: S0S1, H0S1, S0H1, H0H1, D0S1, D0H1, S0D1, H0D1; D: that level isn't driven
        public bool Drives(int i, bool level)
        {
            var d = cnf[i].Value >> 8 & 7;
            return level ? d < 6 : d != 4 && d != 5;
        }

        public void Show(int i, bool level)
        {
            if(Record && Connections[i].IsSet != level)
            {
                edges.Add($"{chip.Now / 1000} {i} {(level ? 1 : 0)}");
            }
            Connections[i].Set(level);
        }

        public bool Record { get; set; }        // every edge the chip makes on this port: "nanoseconds pin level"
        public void WriteEdges(string file) => System.IO.File.WriteAllLines(file, edges);

        private bool Hears(int i) => (cnf[i].Value & 2) == 0;

        public void Sense()
        {
            uint now = 0;
            for(var i = 0; i < 32; i++)
            {
                var s = cnf[i].Value >> 16 & 3;
                if(s >= 2 && Hears(i) && pins.Level(first + i) == (s == 2))
                {
                    now |= 1u << i;
                }
            }
            if(now != sensed)
            {
                latch.Value |= now & ~sensed;
                sensed = now;
                Detect();
            }
        }

        private void Detect()
        {
            var now = (ByLatch ? latch.Value : sensed) != 0;
            if(now && !detect)
            {
                detect = true;
                pins.Detected?.Invoke(first / 32);
            }
            detect = now;
        }

        private bool ByLatch => regs.Reg("DETECTMODE").Value != 0;

        // it keeps its settings through System OFF and the reset that ends it
        public override void Reset()
        {
            if(chip.Why == "OFF")
            {
                return;
            }
            regs.Reset();
            sensed = 0;
            detect = false;
            for(var i = 0; i < 32; i++)
            {
                pins.Settle(first + i);
                Connections[i].Unset();
            }
        }

        public long Size => 0x300;
        public NrfRegs Registers => regs;

        private readonly List<string> edges = new List<string>();
        private uint sensed;
        private bool detect;
        private readonly int first;
        private readonly long start;             // where the block's window begins in its registers
        private readonly NrfReg output, direction, latch;
        private readonly NrfReg[] cnf;
        private readonly NrfRegs regs;
        private readonly NrfChip chip;
        private readonly NrfPins pins;
    }
}

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // The wires of a bus on the board, between pins of the chip and the parts there. Any serial block can be joined to any pins, and only the firmware says which:
    // so parts hang on the wires, and a block finds them when its PSEL registers name these pins. Stands on a port: "wires: Miscellaneous.BoardmanNrfWires @ gpio0 1000 { port: gpio0; i2c: "P0.6 P0.8" }".
    public class BoardmanNrfWires : IGPIOReceiver, IRegisterablePeripheral<II2CPeripheral, NumberRegistrationPoint<int>>, IRegisterablePeripheral<ISPIPeripheral, NullRegistrationPoint>
    {
        // i2c: "P0.6 P0.8", SCL and SDA; spi: "P0.19 P0.20 P0.21", SCK, MOSI and MISO, "-" for one that the board doesn't have
        public BoardmanNrfWires(IMachine machine, BoardmanNrfGpio port, string i2c = null, string spi = null)
        {
            this.machine = machine;
            pins = (i2c ?? spi).Split(' ').Select(p => p == "-" ? -1 : NrfPins.Number(p)).ToArray();
            isI2c = i2c != null;
            port.Pins.Wires.Add(this);
        }

        public static II2CPeripheral I2c(NrfPins chip, int scl, int sda, int address) =>
            chip.Wires.Where(w => w.isI2c && w.pins[0] == scl && w.pins[1] == sda).Select(w => w.i2c.TryGetValue(address, out var p) ? p : null).FirstOrDefault(p => p != null);

        // a block may leave MOSI or MISO unconnected; joined to another pin it isn't this bus
        public static ISPIPeripheral Spi(NrfPins chip, int sck, int mosi, int miso) =>
            chip.Wires.Where(w => !w.isI2c && w.pins[0] == sck && (mosi < 0 || mosi == w.pins[1]) && (miso < 0 || miso == w.pins[2])).Select(w => w.spi).FirstOrDefault(p => p != null);

        public void Register(II2CPeripheral peripheral, NumberRegistrationPoint<int> registrationPoint)
        {
            machine.RegisterAsAChildOf(this, peripheral, registrationPoint);
            i2c[registrationPoint.Address] = peripheral;
        }

        public void Unregister(II2CPeripheral peripheral)
        {
            machine.UnregisterAsAChildOf(this, peripheral);
            foreach(var k in i2c.Where(x => x.Value == peripheral).Select(x => x.Key).ToArray())
            {
                i2c.Remove(k);
            }
        }

        public void Register(ISPIPeripheral peripheral, NullRegistrationPoint registrationPoint)
        {
            machine.RegisterAsAChildOf(this, peripheral, registrationPoint);
            spi = peripheral;
        }

        public void Unregister(ISPIPeripheral peripheral)
        {
            machine.UnregisterAsAChildOf(this, peripheral);
            spi = null;
        }

        public void Reset()
        {
        }

        public void OnGPIO(int number, bool value)        // only so that a port takes it
        {
        }

        private ISPIPeripheral spi;
        private readonly bool isI2c;
        private readonly int[] pins;
        private readonly IMachine machine;
        private readonly Dictionary<int, II2CPeripheral> i2c = new Dictionary<int, II2CPeripheral>();
    }
}

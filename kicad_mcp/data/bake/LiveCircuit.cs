// A baked circuit (BakedCircuit.cs) beside the firmware, in the same Renode: every `slice` of virtual time it takes the pins as
// the firmware left them, runs the circuit on, and gives the firmware its levels and volts. What cosim.py's lockstep does with
// ngspice in another process, without the way between them. An STM32's GPIO and timer registers are read as
// backend_renode.py's decode_pin and timer_duty read them; a chip of boardman's own (layout "told") says how its pins are.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;

using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.Sensor;
using Antmicro.Renode.Peripherals.Timers;
using Antmicro.Renode.Time;
using Newtonsoft.Json.Linq;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class LiveCircuit : IPeripheral
    {
        public LiveCircuit(IMachine machine)
        {
            this.machine = machine;
            timer = new LimitTimer(machine.ClockSource, 1000000000, this, "slice", 1000000, eventEnabled: true, enabled: false);
            timer.LimitReached += Tick;
            machine.MachineReset += _ => Again();
        }

        private const double SliceWork = 1e8;   // operations, 5 to 20 ns each: a slice that needs a second has gone wrong

        public void Reset() { }                 // the circuit goes on when the chip is reset

        // ------------------------------------------------------------------ the baked model
        public static BakedModel Load(JObject d)
        {
            var m = new BakedModel();
            Fill(m, d);
            m.blocks = ((JArray)d["blocks"]).Select(b => { var k = new BakedBlock(); Fill(k, (JObject)b); return k; }).ToArray();
            m.Prepare();
            return m;
        }

        private static void Fill(object o, JObject d)
        {
            foreach(var p in d.Properties().Where(p => p.Name != "blocks"))
            {
                var f = o.GetType().GetField(p.Name, BindingFlags.Public | BindingFlags.Instance);
                if(f == null) throw new ArgumentException("the solver has no field " + p.Name);
                f.SetValue(o, p.Value.ToObject(f.FieldType));
            }
        }

        // runner.mjs in here: a model run on its own, to try and to check it. Files in and out.
        public string Try(string path)
        {
            var q = JObject.Parse(File.ReadAllText(path));
            var m = Load((JObject)q["model"]);
            if(!((bool?)q["leaps"] ?? true)) m.leapsAllowed = false;
            m.afresh = true;
            m.ResetWork((double?)q["most"] ?? 1e300);
            var ok = m.Start(q["start"].ToObject<double[]>());
            var changes = ((JArray)q["changes"]).Select(c => c.ToObject<double[]>()).OrderBy(c => c[0]).ToList();
            foreach(var l in (q["later"] as JArray) ?? new JArray()) m.Later((double)l[0], (int)l[1], (double)l[2]);
            var save = q["save"].ToObject<int[][]>();
            var n = (int)q["n"];
            var slice = (double)q["slice"];
            var most = (double?)q["most_s"] ?? 60;
            foreach(var b in m.blocks) b.ResetStats();
            var watch = System.Diagnostics.Stopwatch.StartNew();
            var rows = new List<double[][]>();
            var k = 0;
            for(var s = 0; ok && s < n && watch.Elapsed.TotalSeconds < most && !m.Failed(); s++)
            {
                for(; k < changes.Count && changes[k][0] <= s; k++)
                {
                    var c = changes[k];
                    if(c.Length == 3) m.SetLevel((int)c[1], c[2]);
                    else m.SetPwm((int)c[1], c[2], c[3]);
                }
                m.Advance((s + 1) * slice);
                rows.Add(save.Select(x => m.Take(x[0], x[1])).ToArray());
                foreach(var b in m.blocks) b.ResetStats();
            }
            var wall = watch.Elapsed.TotalSeconds;
            File.WriteAllText(path, Newtonsoft.Json.JsonConvert.SerializeObject(new
            {
                rows, wall, started = ok, failed = rows.Count < n || m.Failed(), work = m.blocks.Sum(b => b.work),
                blocks = m.blocks.Select(b => new { b.steps, b.refused, b.evals, b.leaps, b.leapErr }).ToArray()
            }));
            return "done";
        }

        // ------------------------------------------------------------------ beside the firmware
        public string Attach(string path)
        {
            var q = JObject.Parse(File.ReadAllText(path));
            timer.Enabled = false;
            lock(sync)
            {
                circuit = Load((JObject)q["model"]);
                slice = (double)q["slice"];
                f1 = (string)q["layout"] == "f1";
                var told = (string)q["layout"] == "told";
                clock = (double?)q["timer_clock"] ?? 0;        // of every timer; without it each has the one that it has here
                pins.Clear();
                foreach(var p in (JArray)q["pins"])
                {
                    var pin = new Pin
                    {
                        Port = machine["sysbus." + (string)p["port"]] as IDoubleWordPeripheral, Line = (int)p["line"],
                        Drive = (int)p["drv"], On = (int)p["oe"], Up = (int)p["pu"], Down = (int)p["pd"],
                        Block = (int)p["at"][0], Unknown = (int)p["at"][1], Channel = (int?)p["channel"] ?? -1,
                        Digital = (bool)p["digital"], Level = -1, Volts = double.NaN
                    };
                    foreach(var t in ((JObject)p["timers"]).Properties())
                    {
                        pin.Timers[int.Parse(t.Name)] = Tuple.Create((string)t.Value[0], (int)t.Value[1], (bool)t.Value[2]);
                    }
                    if(told) pin.Tell = Call<Func<int, double[]>>(pin.Port, "State");
                    pins.Add(pin);
                }
                timers.Clear();
                foreach(var t in ((JObject)q["timers"]).Properties())
                {
                    timers[t.Name] = new Timer
                    {
                        At = (ulong)t.Value["at"], Moe = (bool)t.Value["moe"],
                        Counter = machine["sysbus." + t.Name] as LimitTimer
                    };
                }
                var converter = q["adc"].Type == JTokenType.Null ? null : machine["sysbus." + (string)q["adc"]];
                adc = converter as IADC;
                pinVolts = told && converter != null ? Call<Action<int, double>>(converter, "SetPinVolts") : null;
                supplied = told && converter != null ? Call<Action<double>>(converter, "set_Supply") : null;
                vref = (double)q["vref"];
                vdd = q["vdd"].ToObject<int[]>();
                vdda = q["vdda"].ToObject<int[]>();
                schmitt = q["schmitt"].ToObject<double[]>();
                save = q["save"].ToObject<int[][]>();
                circuit.ResetWork(20 * SliceWork);
                ok = circuit.Start(q["start"].ToObject<double[]>());
                foreach(var b in circuit.blocks) b.ResetStats();
                rows = new MemoryStream();
                count = 0;
                spent = 0;
                Outputs();
            }
            timer.Limit = (ulong)Math.Round(slice * 1e9);
            timer.Value = timer.Limit;
            timer.Enabled = true;
            return ok ? "ok" : "no operating point";
        }

        // The pulls of the pins the circuit doesn't have, put into what the firmware reads from a port (an F0-style one): what
        // backend_renode.py's _pull_hooks does in Python, for a port the firmware may read all the time. free: "line pull;..",
        // pull: what a resistor on the board does (1 up, 2 down, 0 none)
        public void Pulls(string port, string free)
        {
            var p = (IDoubleWordPeripheral)machine["sysbus." + port];
            var lines = free.Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries).Select(x => x.Split(' ').Select(int.Parse).ToArray()).ToArray();
            var bus = machine.SystemBus;
            bus.ClearHookAfterPeripheralRead<uint>((IBusPeripheral)p);
            if(lines.Length == 0) return;
            bus.SetHookAfterPeripheralRead<uint>((IBusPeripheral)p, (value, offset) =>
            {
                if(offset != 16) return value;
                var mode = p.ReadDoubleWord(0);
                var pull = p.ReadDoubleWord(12);
                foreach(var l in lines)
                {
                    if((mode >> (2 * l[0]) & 3) != 0) continue;
                    var own = pull >> (2 * l[0]) & 3;
                    var way = own != 0 ? own : (uint)l[1];
                    if(way == 1) value |= 1u << l[0];
                    else if(way == 2) value &= ~(1u << l[0]);
                }
                return value;
            });
        }

        private static T Call<T>(object of, string method) where T : Delegate => (T)Delegate.CreateDelegate(typeof(T), of, method);

        public void Detach()
        {
            timer.Enabled = false;
            circuit = null;
        }

        // changes of inputs from the user, "input value" or "input at value" (seconds of circuit time), separated by ;
        public void Set(string changes)
        {
            lock(sync)
            {
                var told = new HashSet<int>();
                foreach(var c in changes.Split(';'))
                {
                    var w = c.Split(' ').Select(x => double.Parse(x, System.Globalization.CultureInfo.InvariantCulture)).ToArray();
                    if(told.Add((int)w[0])) circuit.Cancel((int)w[0]);
                    if(w.Length == 2) circuit.SetLevel((int)w[0], w[1]);
                    else circuit.Later(w[1], (int)w[0], w[2]);
                }
            }
        }

        // the slices since the last call, 4 floats (last, min, max, mean) for each saved vector, into a file; answers with
        // how many, the wall seconds the circuit took, and what went wrong
        public string Drain(string path)
        {
            lock(sync)
            {
                File.WriteAllBytes(path, rows.ToArray());
                rows.SetLength(0);
                var s = System.FormattableString.Invariant($"{count} {spent:R} {(circuit.Failed() ? "failed" : "ok")}");
                count = 0;
                spent = 0;
                return s;
            }
        }

        // ------------------------------------------------------------------ one slice
        private void Tick()
        {
            if(circuit == null) return;
            lock(sync)
            {
                var from = System.Diagnostics.Stopwatch.GetTimestamp();
                circuit.ResetWork(SliceWork);
                circuit.Advance(circuit.t + slice);
                Inputs();
                var w = new BinaryWriter(rows);
                foreach(var x in save)
                {
                    foreach(var v in circuit.Take(x[0], x[1])) w.Write((float)v);
                }
                foreach(var b in circuit.blocks) b.ResetStats();
                Outputs();
                count++;
                spent += (System.Diagnostics.Stopwatch.GetTimestamp() - from) / (double)System.Diagnostics.Stopwatch.Frequency;
            }
        }

        private double Now(int block, int i)
        {
            var b = circuit.blocks[block];
            return b.leaping ? b.w[i] : b.x[i];
        }

        private void Inputs()
        {
            var supply = Now(vdd[0], vdd[1]);
            var analog = Now(vdda[0], vdda[1]);
            var lo = schmitt[0] * supply;
            var hi = schmitt[1] * supply + schmitt[2];
            supplied?.Invoke(supply);
            foreach(var p in pins)
            {
                var v = Now(p.Block, p.Unknown);
                if(p.Channel >= 0 && pinVolts != null)
                {
                    if(double.IsNaN(p.Volts) || Math.Abs(v - p.Volts) > 5e-5) Volts(p, Math.Max(v, 0));
                }
                else if(p.Channel >= 0 && adc != null)
                {
                    var seen = analog > 0 ? Math.Min(Math.Max(v * vref / analog, 0), vref) : 0;
                    if(double.IsNaN(p.Volts) || Math.Abs(seen - p.Volts) > 5e-5) Volts(p, seen);
                }
                if(!p.Digital || p.Driven) continue;
                var level = v >= hi ? 1 : v <= lo ? 0 : p.Level < 0 ? (v > (lo + hi) / 2 ? 1 : 0) : p.Level;
                if(level != p.Level) Level(p, level);
            }
        }

        private void Volts(Pin p, double v)
        {
            p.Volts = v;
            if(pinVolts != null) pinVolts(p.Channel, v);
            else adc.SetVoltage((uint)Math.Round(v * 1e6), p.Channel);
        }

        private void Level(Pin p, int level)
        {
            p.Level = level;
            ((IGPIOReceiver)p.Port).OnGPIO(p.Line, level == 1);
        }

        private void Again()                    // the chip was reset: its ports have forgotten what the board does to them
        {
            if(circuit == null) return;
            foreach(var p in pins)
            {
                if(p.Digital && p.Level >= 0) Level(p, p.Level);
                if(p.Channel >= 0 && (adc != null || pinVolts != null) && !double.IsNaN(p.Volts)) Volts(p, p.Volts);
            }
        }

        private void Outputs()
        {
            foreach(var t in timers.Values) t.Read = false;
            foreach(var p in pins)
            {
                int mode, af = -1, pull = 0;    // 0 in, 1 out, 2 other function, 3 analog; 1 up, 2 down
                bool high;
                if(p.Tell != null)
                {
                    var s = p.Tell(p.Line);
                    p.Driven = s[0] != 0;
                    circuit.SetLevel(p.On, s[0]);
                    circuit.SetLevel(p.Up, !p.Driven && s[1] == 1 ? 1 : 0);
                    circuit.SetLevel(p.Down, !p.Driven && s[1] == 2 ? 1 : 0);
                    if(s[4] > 0 && s[4] < 1) circuit.SetPwm(p.Drive, s[3], s[4]);
                    else circuit.SetLevel(p.Drive, s[4] >= 0 ? s[4] : s[2]);
                    if(p.Driven) p.Level = -1;
                    continue;
                }
                if(f1)
                {
                    var cfg = (p.Port.ReadDoubleWord(p.Line < 8 ? 0 : 4) >> (4 * (p.Line % 8))) & 15;
                    high = ((p.Port.ReadDoubleWord(12) >> p.Line) & 1) == 1;
                    if((cfg & 3) == 0)
                    {
                        mode = (cfg >> 2) == 0 ? 3 : 0;
                        pull = (cfg >> 2) != 2 ? 0 : Kept(p) ? 1 : 2;
                    }
                    else mode = ((cfg >> 2) & 2) != 0 ? 2 : 1;
                }
                else
                {
                    mode = (int)(p.Port.ReadDoubleWord(0) >> (2 * p.Line)) & 3;
                    high = ((p.Port.ReadDoubleWord(0x14) >> p.Line) & 1) == 1;
                    pull = (int)(p.Port.ReadDoubleWord(0x0C) >> (2 * p.Line)) & 3;
                    if(mode == 2) af = (int)(p.Port.ReadDoubleWord(p.Line < 8 ? 0x20 : 0x24) >> (4 * (p.Line % 8))) & 15;
                }
                double duty = -1, hz = 0;
                if(mode == 2 && (p.Timers.TryGetValue(af, out var ch) || p.Timers.TryGetValue(-1, out ch)) && timers.TryGetValue(ch.Item1, out var t))
                {
                    duty = Duty(t, ch.Item2, ch.Item3);
                    hz = (clock > 0 ? clock : t.Counter?.Frequency ?? 8e6) / ((t.Psc + 1.0) * (t.Arr + 1.0));
                }
                p.Driven = mode == 1 || duty >= 0;
                circuit.SetLevel(p.On, p.Driven ? 1 : 0);
                circuit.SetLevel(p.Up, !p.Driven && mode != 3 && pull == 1 ? 1 : 0);
                circuit.SetLevel(p.Down, !p.Driven && mode != 3 && pull == 2 ? 1 : 0);
                if(duty >= 0) circuit.SetPwm(p.Drive, hz, duty);
                else circuit.SetLevel(p.Drive, mode == 1 && high ? 1 : 0);
                if(p.Driven) p.Level = -1;
            }
        }

        private bool Kept(Pin p)                // an F1 input's pull is chosen in a register Renode doesn't keep: through the bus, whose hook does
        {
            var at = machine.SystemBus.GetRegisteredPeripherals().First(x => x.Peripheral == p.Port).RegistrationPoint.Range.StartAddress;
            return ((machine.SystemBus.ReadDoubleWord(at + 12) >> p.Line) & 1) == 1;
        }

        private double Duty(Timer t, int ch, bool n)
        {
            var bus = machine.SystemBus;
            if(!t.Read)
            {
                t.Read = true;
                t.Cr1 = bus.ReadDoubleWord(t.At);
                t.Ccmr1 = bus.ReadDoubleWord(t.At + 0x18);
                t.Ccmr2 = bus.ReadDoubleWord(t.At + 0x1C);
                t.Ccer = bus.ReadDoubleWord(t.At + 0x20);
                t.Psc = bus.ReadDoubleWord(t.At + 0x28);
                t.Arr = bus.ReadDoubleWord(t.At + 0x2C);
                t.On = !t.Moe || (bus.ReadDoubleWord(t.At + 0x44) & (1u << 15 | 1u << 14)) != 0;
            }
            var on = (t.Ccer >> (4 * ch) & 1) == 1;
            var onN = (t.Ccer >> (4 * ch + 2) & 1) == 1;
            if((t.Cr1 & 1) == 0 || !(n ? onN : on) || !t.On) return -1;
            var ccmr = ch < 2 ? t.Ccmr1 : t.Ccmr2;
            if((ccmr >> (ch % 2 == 0 ? 0 : 8) & 3) != 0) return -1;
            var how = ccmr >> (ch % 2 == 0 ? 4 : 12) & 7;
            double duty;
            if(how == 4) duty = 0;
            else if(how == 5) duty = 1;
            else if(how >= 6)
            {
                duty = t.Arr > 0 ? Math.Min(1.0, bus.ReadDoubleWord(t.At + 0x34 + 4 * (ulong)ch) / (t.Arr + 1.0)) : 0;
                if(how == 7) duty = 1 - duty;
            }
            else return -1;
            if(n && on) duty = 1 - duty;
            if((t.Ccer >> (4 * ch + (n ? 3 : 1)) & 1) == 1) duty = 1 - duty;
            return Math.Round(duty, 4);
        }

        private class Pin
        {
            public IDoubleWordPeripheral Port;
            public int Line, Drive, On, Up, Down, Block, Unknown, Channel, Level;
            public bool Digital, Driven;
            public double Volts;
            public Func<int, double[]> Tell;
            public Dictionary<int, Tuple<string, int, bool>> Timers = new Dictionary<int, Tuple<string, int, bool>>();
        }

        private class Timer
        {
            public ulong At;
            public LimitTimer Counter;
            public bool Moe, Read, On;
            public uint Cr1, Ccmr1, Ccmr2, Ccer, Psc, Arr;
        }

        private readonly IMachine machine;
        private readonly LimitTimer timer;
        private readonly object sync = new object();
        private readonly List<Pin> pins = new List<Pin>();
        private readonly Dictionary<string, Timer> timers = new Dictionary<string, Timer>();
        private BakedModel circuit;
        private bool f1, ok;
        private double slice, clock, vref, spent;
        private int count;
        private int[] vdd, vdda;
        private int[][] save;
        private double[] schmitt;
        private IADC adc;
        private Action<int, double> pinVolts;
        private Action<double> supplied;
        private MemoryStream rows = new MemoryStream();
    }
}

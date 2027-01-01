// What a processor in Renode does, for the bench's inside view (sim/inside): each register or variable that changes, with the
// instruction that touched it, when, and the calls that led there; each interrupt; and how often what doesn't change is used.
// Nothing here knows a chip: the blocks, their addresses, their registers' names and which interrupts are theirs are asked of
// the machine. probe.mjs is the same for the JavaScript simulators; both answer in the words of sim/inside/probe.py.
//
// It only looks: Renode calls it at each access, and it changes neither a value nor the time. Closed, nothing of it is left.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;

using Antmicro.Renode.Core;
using Antmicro.Renode.Logging.Profiling;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Peripherals.Memory;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class Probe : IPeripheral
    {
        public Probe(IMachine machine)
        {
            this.machine = machine;
            onBegin = Begin;
            onEnd = End;
        }

        public void Reset() { }

        // ------------------------------------------------------------------ what the machine has
        // {blocks: [{name, type, at, size, registers: {name: address}}], irqs: {exception number: [blocks whose line it is]},
        // from: {block: [blocks one of whose lines runs into it]}}
        public string Describe(string path)
        {
            var bus = machine.SystemBus;
            var blocks = new List<object>();
            var irqs = new Dictionary<int, List<string>>();
            var from = new Dictionary<string, List<string>>();
            foreach(var r in bus.GetRegisteredPeripherals().Where(r => !(r.Peripheral is MappedMemory) && !(r.Peripheral is ICPU)))
            {
                if(!(r.RegistrationPoint is BusRangeRegistration at)) continue;
                machine.TryGetLocalName(r.Peripheral, out var name);
                blocks.Add(new { name, type = r.Peripheral.GetType().Name, at = at.Range.StartAddress, size = at.Range.Size, registers = Registers(r.Peripheral, (long)at.Range.StartAddress) });
            }
            var all = machine.GetRegisteredPeripherals().Select(x => x.Peripheral).Distinct().ToArray();
            choosers = all.Where(p => p is ILocalGPIOReceiver && p.GetType().Name.Contains("Syscfg")).SelectMany(p => Enumerable.Range(0, 16).Select(port =>
                (((ILocalGPIOReceiver)p).GetLocalReceiver(port), (INumberedGPIOOutput)p))).ToDictionary(x => x.Item1, x => x.Item2);
            foreach(var p in all)
            {
                if(!machine.TryGetLocalName(p, out var name)) continue;
                foreach(var line in Lines(p)) Follow(line, name, irqs, from, 0);
            }
            File.WriteAllText(path, JsonConvert.SerializeObject(new { blocks, irqs, from }));
            return "done";
        }

        // the registers a peripheral's own C# names: its nested enums called ...Registers
        private static Dictionary<string, long> Registers(object p, long at)
        {
            var found = new Dictionary<string, long>();
            for(var t = p.GetType(); t != null; t = t.BaseType)
            {
                foreach(var n in t.GetNestedTypes(BindingFlags.NonPublic | BindingFlags.Public).Where(n => n.IsEnum && n.Name.Contains("Register")))
                {
                    foreach(var v in Enum.GetValues(n)) found[v.ToString()] = at + Convert.ToInt64(v);
                }
            }
            return found;
        }

        private static IEnumerable<IGPIO> Lines(object p)
        {
            var own = p.GetType().GetProperties().Where(q => typeof(IGPIO).IsAssignableFrom(q.PropertyType) && q.GetIndexParameters().Length == 0)
                       .Select(q => q.GetValue(p) as IGPIO);
            var numbered = p is INumberedGPIOOutput many ? many.Connections.Values : Enumerable.Empty<IGPIO>();
            return own.Concat(numbered).Where(x => x != null).Distinct();
        }

        // where a line of a block ends, straight or through what gathers several into one: at the interrupt controller or in another block
        private void Follow(IGPIO line, string name, Dictionary<int, List<string>> irqs, Dictionary<string, List<string>> from, int depth)
        {
            foreach(var end in line.Endpoints)
            {
                if(end.Receiver is IRQControllers.NVIC) Note(irqs, end.Number + 16, name);
                else if(choosers.TryGetValue(end.Receiver, out var chooser))    // pin n of the port that is chosen goes on as line n
                {
                    if(depth < 3) Follow(chooser.Connections[end.Number], name, irqs, from, depth + 1);
                }
                else if(end.Receiver.GetType().Name.Contains("Combined"))
                {
                    if(depth < 3) foreach(var next in Lines(end.Receiver)) Follow(next, name, irqs, from, depth + 1);
                }
                else if(end.Receiver is IPeripheral p && machine.TryGetLocalName(p, out var to) && to != name) Note(from, to, name);
            }
        }

        private static void Note<T>(Dictionary<T, List<string>> under, T key, string name)
        {
            if(!under.TryGetValue(key, out var names)) under[key] = names = new List<string>();
            if(!names.Contains(name)) names.Add(name);
        }

        // ------------------------------------------------------------------ on and off
        // {sp, fp, ra: the numbers of those registers, frames: how to get from any instruction to its caller (sim/inside/elf_code.py),
        // aside: the instructions that only put registers aside, most, window: how many changes in how many seconds a place may tell of, lines: the blocks whose numbered lines are
        // the chip's pins}
        public string Open(string path)
        {
            Close();
            var q = JObject.Parse(File.ReadAllText(path));
            cpu = machine.SystemBus.GetCPUs().OfType<TranslationCPU>().First();
            sp = (int)q["sp"];
            ra = (int)q["ra"];
            most = (int)q["most"];
            window = (double)q["window"];
            fp = (int)q["fp"];
            frames = q["frames"].ToObject<long[][]>();
            aside = q["aside"].ToObject<HashSet<ulong>>();
            reads.Clear();
            writes.Clear();
            codes.Clear();
            fresh.Clear();
            handled.Clear();
            events.Clear();
            paths.Clear();
            active.Clear();
            lost = 0;
            lastTime = entered = -1;
            numbered = machine.SystemBus.GetRegisteredPeripherals().Any(r => r.Peripheral is IRQControllers.NVIC);
            if(!hooked) { cpu.AddHookAtInterruptBegin(onBegin); cpu.AddHookAtInterruptEnd(onEnd); hooked = true; }     // Renode can't take them off
            cpu.SetHookAtMemoryAccess(Access);
            cpu.ClearTranslationCache();
            foreach(var name in q["lines"].ToObject<string[]>()) Listen(name);
            open = true;
            return "ok";
        }

        public void Close()
        {
            if(!open) return;
            open = false;
            cpu.SetHookAtMemoryAccess(null);
            cpu.ClearTranslationCache();
            foreach(var l in listening) l.Item1.RemoveStateChangedHook(l.Item2);
            listening.Clear();
        }

        private void Listen(string name)
        {
            var p = machine["sysbus." + name] as IPeripheral;
            var at = machine.SystemBus.GetRegisteredPeripherals().First(r => r.Peripheral == p).RegistrationPoint.Range.StartAddress;
            foreach(var c in ((INumberedGPIOOutput)p).Connections)
            {
                if(!(c.Value is GPIO line)) continue;
                var place = new Seen { Value = line.IsSet ? 1u : 0u };
                Action<bool> hook = on =>
                {
                    if(place.Value == (on ? 1u : 0u)) return;
                    place.Value = on ? 1u : 0u;
                    if(place.Changes.Rests(Clock(), window, most)) pinMoved = true;
                    if(pinMoved) Tell(LINE, 0, at, (uint)c.Key, place.Value, 1 - place.Value);
                };
                line.AddStateChangedHook(hook);
                listening.Add(Tuple.Create(line, hook));
            }
        }

        // what was seen since the last time: see sim/inside/probe.py
        public string Drain(string path)
        {
            var s = new StringBuilder("{\"lost\":").Append(lost).Append(",\"events\":[");
            s.Append(string.Join(",", events)).Append("],\"used\":[");
            var comma = "";
            foreach(var kv in reads.Concat(writes))
            {
                var x = kv.Value;
                if(x.Block && x.Count > 0) { s.Append(comma).Append('[').Append(kv.Key >> 32).Append(',').Append(kv.Key & 0xFFFFFFFF).Append(',').Append(x.Count).Append(']'); comma = ","; }
                x.Count = 0;
            }
            s.Append("],\"irqs\":{").Append(string.Join(",", handled.Select(c => $"\"{c.Key}\":{c.Value}")));
            s.Append("},\"paths\":{").Append(string.Join(",", paths.Where(p => !p.Value.Told).Select(p => $"\"{p.Value.Id}\":[{p.Key}]"))).Append("}}");
            foreach(var p in paths.Values) p.Told = true;
            events.Clear();
            handled.Clear();
            lost = 0;
            File.WriteAllText(path, s.ToString());
            return "done";
        }

        // ------------------------------------------------------------------ what happens
        private void Access(ulong pc, MemoryOperation what, ulong _, ulong at, uint width, ulong value)
        {
            if(entered >= 0) Ask();
            var moved = pinMoved;
            pinMoved = false;
            switch(what)
            {
            case MemoryOperation.MemoryIORead: Site(reads, READ, pc, at, width, value, true); break;
            case MemoryOperation.MemoryIOWrite: Site(writes, WRITE, pc, at, width, value, true, moved); break;
            case MemoryOperation.MemoryWrite: if(aside.Contains(pc)) fresh.Remove(at); else Site(writes, STORE, pc, at, width, value, false); break;
            case MemoryOperation.MemoryRead: if(fresh.Count > 0 && fresh.TryGetValue(at, out var f) && f.Users.Add(pc)) Tell(USE, pc, at, width, value, f.Was); break;
            }
        }

        // one instruction on one address. Told is a value that isn't the one before, and of a place that never rests only the first few
        private void Site(Dictionary<ulong, Seen> way, int kind, ulong pc, ulong at, uint width, ulong value, bool block, bool moved = false)
        {
            var key = pc << 32 | at;
            if(!way.TryGetValue(key, out var s))
            {
                way[key] = new Seen { Value = value, Count = 1, Block = block };
                if(!codes.TryGetValue(pc, out var c)) codes[pc] = c = new Seen();
                if(c.Changes.Rests(Clock(), window, 2 * most)) Changed(kind, pc, at, width, value, null);
                return;
            }
            s.Count++;
            var was = s.Value;
            s.Value = value;
            if(kind == STORE && fresh.TryGetValue(at, out var other)) was = other.Value;       // what another instruction put there since
            if(was == value && !moved) return;
            var t = Clock();
            if(!codes.TryGetValue(pc, out var code)) codes[pc] = code = new Seen();
            var had = s.Had(value, t);
            var tell = s.Changes.Rests(t, window, most) & code.Changes.Rests(t, window, 2 * most);
            if(!tell && !had) tell = s.News.Rests(t, window, most) & code.News.Rests(t, window, 2 * most);
            if(!tell) { fresh.Remove(at); return; }
            Changed(kind, pc, at, width, value, was);
        }

        private void Changed(int kind, ulong pc, ulong at, uint width, ulong value, ulong? was)
        {
            Tell(kind, pc, at, width, value, was);
            if(kind != STORE) return;
            if(fresh.Count > 4096) fresh.Clear();
            fresh[at] = new Fresh { Was = was, Value = value };
        }

        // An Arm M's hook only says that it is an interrupt: which, its controller knows from the handler's first access on
        private void Begin(ulong number)
        {
            if(!open) return;
            active.Push(number);
            entered = Now();
            if(!numbered) Took(number);
        }

        private void End(ulong number)
        {
            if(!open || active.Count == 0) return;
            if(entered >= 0) Ask();
            active.Pop();
        }

        private void Ask() => Took(machine.SystemBus.ReadDoubleWord(ICSR, cpu) & 0x1FF);

        private void Took(ulong number)
        {
            active.Pop();
            active.Push(number);
            var n = handled[number] = handled.TryGetValue(number, out var c) ? c + 1 : 1;
            var t = entered;
            entered = -1;
            if(n <= most) Tell(BEGIN, 0, number, 0, 0, null, t);
        }

        // where each caller goes on, innermost first; -1 and the instruction that was interrupted, where an interrupt came in between
        private string Callers(ulong pc)
        {
            var at = (long)pc;
            var here = (long)cpu.GetRegister(sp).RawValue;
            var frame = (long)cpu.GetRegister(fp).RawValue;
            long? back = (long)cpu.GetRegister(ra).RawValue;
            var said = new StringBuilder();
            for(var n = 0; n < MOST_CALLERS; n++)
            {
                var r = RowOf(at);
                if(r == null) break;
                var cfa = (r[2] == fp ? frame : here) + r[3];
                var to = r[4] == NONE ? back : Word(cfa + r[4]);
                if(r[5] != NONE) frame = Word(cfa + r[5]);
                if(to == null || to < 2) break;
                here = cfa;
                back = null;
                if(to >= EXCEPTION)
                {
                    at = Word(cfa + 24);                    // what the processor put aside: r0-r3, r12, lr, pc, xpsr
                    back = Word(cfa + 20);
                    here = cfa + 32;
                    said.Append(said.Length > 0 ? "," : "").Append("-1,").Append(at);
                    continue;
                }
                at = to.Value - 2 | 1;                      // inside the call, not after it
                at--;
                said.Append(said.Length > 0 ? "," : "").Append(at);
            }
            return said.ToString();
        }

        private long Word(long at) => machine.SystemBus.ReadDoubleWord((ulong)at);

        private long[] RowOf(long at)
        {
            int a = 0, b = frames.Length;
            while(a < b) { var m = (a + b) / 2; if(frames[m][0] <= at) a = m + 1; else b = m; }
            return a > 0 && at < frames[a - 1][1] ? frames[a - 1] : null;
        }

        private void Tell(int kind, ulong pc, ulong at, uint width, ulong value, ulong? was, double t = -1)
        {
            if(events.Count >= MOST_EVENTS) { lost++; return; }
            var key = pc == 0 ? "" : Callers(pc);
            if(!paths.TryGetValue(key, out var p)) paths[key] = p = new Path_ { Id = paths.Count };
            events.Add($"[{Text(t < 0 ? Now() : t)},{kind},{pc},{at},{width},{value},{(was.HasValue ? was.Value.ToString() : "null")},{p.Id},{(active.Count > 0 ? active.Peek() : 0)}]");
        }

        // Renode's clock stands still for many instructions at a time: what the processor ran since it last moved is added
        private double Now()
        {
            var t = Clock();
            var n = cpu.ExecutedInstructions;
            if(t != lastTime) { lastTime = t; lastCount = n; }
            return told = Math.Max(told > t + 1 ? 0 : told, t + (n - lastCount) / (cpu.PerformanceInMips * 1e6));
        }

        private static string Text(double x) => x.ToString("R", CultureInfo.InvariantCulture);

        private double Clock() => machine.ElapsedVirtualTime.TimeElapsed.TotalSeconds;

        // how often something came lately
        private class Pace
        {
            // once more: whether it is one of few. What came often in the last window is told of again after a calm one
            public bool Rests(double t, double window, int most)
            {
                if(t - since > window)
                {
                    restless = changes > most && t - since < 2 * window;
                    since = t;
                    changes = 0;
                }
                return ++changes <= most && !restless;
            }

            private double since;
            private int changes;
            private bool restless;
        }

        // an instruction, or what one instruction does with one address
        private class Seen
        {
            public ulong Value;
            public long Count;
            public bool Block;
            public readonly Pace Changes = new Pace(), News = new Pace();

            // whether it had this value a moment ago: one that goes through the inputs of a converter in turn always reads another
            public bool Had(ulong value, double t)
            {
                var i = Array.IndexOf(values, value);
                var had = i >= 0 && t - times[i] < LATELY;
                if(i < 0) { i = next; next = (next + 1) % values.Length; }
                values[i] = value;
                times[i] = t;
                return had;
            }

            private readonly ulong[] values = new ulong[8];
            private readonly double[] times = Enumerable.Repeat(-1.0, 8).ToArray();
            private int next;
        }
        private class Fresh { public ulong? Was; public ulong Value; public readonly HashSet<ulong> Users = new HashSet<ulong>(); }
        private class Path_ { public int Id; public bool Told; }

        private const int READ = 0, WRITE = 1, USE = 2, STORE = 3, BEGIN = 4, LINE = 5;
        private const int MOST_EVENTS = 20000;          // between two drains
        private const int MOST_CALLERS = 24;
        private const double LATELY = 0.05;
        private const long NONE = 1L << 40, EXCEPTION = 0xFFFFFFE0;
        private const ulong ICSR = 0xE000ED04;      // of an Arm M: the interrupt it is in
        private readonly IMachine machine;
        private readonly Action<ulong> onBegin, onEnd;
        private readonly Dictionary<ulong, Seen> reads = new Dictionary<ulong, Seen>(), writes = new Dictionary<ulong, Seen>(), codes = new Dictionary<ulong, Seen>();
        private readonly List<Tuple<GPIO, Action<bool>>> listening = new List<Tuple<GPIO, Action<bool>>>();
        private readonly Dictionary<ulong, Fresh> fresh = new Dictionary<ulong, Fresh>();
        private readonly Dictionary<ulong, long> handled = new Dictionary<ulong, long>();
        private readonly Dictionary<string, Path_> paths = new Dictionary<string, Path_>();
        private readonly List<string> events = new List<string>();
        private readonly Stack<ulong> active = new Stack<ulong>();
        private TranslationCPU cpu;
        private Dictionary<IGPIOReceiver, INumberedGPIOOutput> choosers = new Dictionary<IGPIOReceiver, INumberedGPIOOutput>();
        private bool open, hooked;
        private int sp, fp, ra, most;
        private long lost;
        private double window, lastTime, told;
        private ulong lastCount;
        private long[][] frames;
        private HashSet<ulong> aside;
        private double entered;             // when an interrupt began of which the number isn't known yet, else -1
        private bool numbered;
        private bool pinMoved;              // since the last access: the write that is told of next did it, even one of the same value
    }
}

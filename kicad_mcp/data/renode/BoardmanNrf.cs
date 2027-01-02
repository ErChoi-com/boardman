//
// Nordic nRF chips, described as data: the register blocks come out of the maker's SVD (modelgen/nrf/layout.py), what the SVD doesn't say out of
// a recipe (modelgen/nrf/recipes), and this file holds only behaviour, written against names. A block never knows its chip or its addresses.
//
// What every block shares (NrfRegs): a task acts when 1 is written or a link fires it; an event sets its register, runs the shortcuts that are
// on, goes out to the links (PPI, or a DPPI channel where registers PUBLISH_* exist) and raises the interrupt while flag and enable are both set. Only
// firmware clears an event.
//
// Time (NrfChip): Renode runs other scheduled actions at the end of a time step (quantum), up to 100 us late. Here every
// event has its own time in picoseconds, kept in one queue per machine on the machine's clock source, and the processor is stopped there. So times
// don't depend on the step.
//
// Plain blocks in this file: PPI, DPPI, TIMER, RTC, CLOCK with POWER, RNG, TEMP, EGU, ECB, WDT, FICR, and the switch for functions that share an address.
// What isn't modelled is logged as a warning when firmware switches it on.
//
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.CompilerServices;
using System.Security.Cryptography;

using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Time;
using Antmicro.Renode.Utilities;
using Newtonsoft.Json.Linq;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // ------------------------------------------------------------------------------------------------ one chip in one machine
    public interface INrfLink
    {
        void Event(uint address);
    }

    public interface INrfTasks
    {
        void Task(uint offset);
        int Order(uint offset);
    }

    public sealed class NrfEvent
    {
        public ulong At;
        public long Order;
        public Action Run;
    }

    public sealed class NrfChip
    {
        public const ulong Us = 1000000;            // one microsecond, in picoseconds
        public const ulong Tick16M = 62500;

        public object Pins;                        // NrfPins
        public bool Vbus;                          // the USB cable's 5 V is there

        public static NrfChip Of(IMachine machine, string data)
        {
            lock(chips)
            {
                if(!chips.TryGetValue(machine, out var chip))
                {
                    chip = new NrfChip(machine, data);
                    chips.Add(machine, chip);
                }
                return chip;
            }
        }

        private NrfChip(IMachine machine, string data)
        {
            Machine = machine;
            lock(files)
            {
                if(!files.TryGetValue(data, out var j))
                {
                    files[data] = j = JObject.Parse(File.ReadAllText(data));
                }
                Data = j;
            }
            entry = new ClockEntry(ulong.MaxValue, TimeInterval.TicksPerSecond, RunDue, machine as IEmulationElement, "nRF events",
                enabled: false, workMode: WorkMode.OneShot);
            machine.ClockSource.AddClockEntry(entry);
            machine.StateChanged += AwaitProcessors;
        }

        // A reset gives each processor a new thread. With several chips in turns, one whose thread isn't there yet misses a turn or not as the
        // host happens to run it, and the same run comes out otherwise: so the chips go on once it is there.
        private void AwaitProcessors(IMachine machine, MachineStateChangedEventArgs e)
        {
            if(e.CurrentState != MachineStateChangedEventArgs.State.Started)
            {
                return;
            }
            foreach(var cpu in Machine.SystemBus.GetCPUs().OfType<BaseCPU>())
            {
                System.Threading.SpinWait.SpinUntil(() => cpu.IsHalted || cpu.TimeHandle.SinkSideActive, ThreadStartMs);
            }
        }

        private const int ThreadStartMs = 2000;    // at most: one that never starts must not hang the others

        // Inside an event: that event's own time. Otherwise the machine's, with the processor's instructions so far counted.
        public ulong Now
        {
            get
            {
                if(running)
                {
                    return current;
                }
                Sync();
                return Math.Max(Machine.ClockSource.CurrentValue.Ticks * 1000, current);
            }
        }

        public void Sync()
        {
            if(!running && Machine.SystemBus.TryGetCurrentCPU(out var cpu))
            {
                (cpu as BaseCPU)?.SyncTime();
            }
        }

        public NrfEvent At(ulong when, Action run)
        {
            var e = new NrfEvent { At = when, Order = ++count, Run = run };
            lock(queue)
            {
                queue.Add(e);
            }
            if(!running)
            {
                Arm();
            }
            return e;
        }

        public NrfEvent After(ulong ps, Action run)
        {
            return At(Now + ps, run);
        }

        public void Cancel(NrfEvent e)
        {
            if(e != null)
            {
                lock(queue)
                {
                    queue.Remove(e);
                }
            }
        }

        // at the next edge of the 16 MHz clock: how long a link takes from event to task
        public ulong NextEdge => (Now / Tick16M + 1) * Tick16M;

        private void Arm()
        {
            NrfEvent head;
            lock(queue)
            {
                head = queue.Min;
            }
            if(head == null)
            {
                return;
            }
            var ns = (head.At + 999) / 1000;
            var now = Machine.ClockSource.CurrentValue.Ticks;
            if(armed == ns && ns > now)
            {
                return;
            }
            armed = ns;
            Machine.ClockSource.ExchangeClockEntryWith(RunDue, e => e.With(period: ns > now ? ns - now : 1, value: 0, enabled: true));
            if(Machine.SystemBus.TryGetCurrentCPU(out var cpu))
            {
                (cpu as TranslationCPU)?.RequestReturn();     // it may have been given more instructions than fit before this
            }
        }

        private void RunDue()
        {
            if(running)
            {
                return;
            }
            running = true;
            armed = 0;
            try
            {
                var limit = Machine.ClockSource.CurrentValue.Ticks * 1000;
                while(true)
                {
                    NrfEvent e;
                    lock(queue)
                    {
                        e = queue.Min;
                        if(e == null || e.At > limit)
                        {
                            break;
                        }
                        queue.Remove(e);
                    }
                    current = Math.Max(current, e.At);
                    e.Run();
                }
            }
            finally
            {
                running = false;
            }
            Arm();
        }

        // ------------------------------------------------------------------ who is where
        public void Put(uint at, INrfTasks block)
        {
            blocks[at] = block;
        }

        public bool Has(uint at) => blocks.ContainsKey(at);

        public void RunTask(uint address)
        {
            if(blocks.TryGetValue(address & ~0xFFFu, out var b))
            {
                b.Task(address & 0xFFF);
            }
            else
            {
                Machine.SystemBus.WriteDoubleWord(address, 1);
            }
        }

        // ------------------------------------------------------------------ what happened when: tasks and events by name, for tests and for looking
        public List<(ulong At, string What)> Trace;

        public void Note(string block, string kind, string name)
        {
            Trace?.Add((Now, $"{block}_{kind}_{name}"));
        }

        public int OrderOf(uint address)
        {
            return blocks.TryGetValue(address & ~0xFFFu, out var b) ? b.Order(address & 0xFFF) : 0;
        }

        // whether the processor is doing this access, or something outside the chip (a loader, a script)
        public static bool FromProcessor(IMachine machine) => machine.SystemBus.TryGetCurrentCPU(out _);

        public readonly IMachine Machine;
        public readonly JObject Data;
        public Func<string, uint> Setting = _ => 0xFFFFFFFF;       // a word of UICR
        public INrfLink Link;
        public readonly Dictionary<uint, INrfLink> Domains = new Dictionary<uint, INrfLink>();     // DPPI controllers by the blocks' address region
        public readonly Dictionary<string, NrfRegs> Bridges = new Dictionary<string, NrfRegs>();   // between those regions
        private readonly Dictionary<(uint Region, uint Channel), List<(NrfRegs Block, NrfTask Task)>> listeners = new Dictionary<(uint, uint), List<(NrfRegs, NrfTask)>>();

        public static uint Region(uint address) => address & 0xFFFC0000;

        public void Listen(NrfRegs block, NrfTask task)
        {
            if((task.Subscribe.Value & 0x80000000) == 0)
            {
                return;
            }
            var key = (Region(block.Base), task.Subscribe.Value & 0xFF);
            if(!listeners.TryGetValue(key, out var l))
            {
                listeners[key] = l = new List<(NrfRegs, NrfTask)>();
            }
            l.RemoveAll(x => x.Task.Subscribe.Value != (0x80000000 | key.Item2));
            if(!l.Any(x => x.Task == task))
            {
                l.Add((block, task));
            }
        }

        // every task that is on this channel now
        public IEnumerable<(NrfRegs, NrfTask)> Listeners(uint region, uint channel)
        {
            return listeners.TryGetValue((region, channel), out var l) ? l.Where(x => x.Task.Subscribe.Value == (0x80000000 | channel)) : Enumerable.Empty<(NrfRegs, NrfTask)>();
        }

        public bool Crystal;                    // the 32 MHz crystal runs: RADIO needs it
        public event Action LowClockChanged;
        public string ResetCause;               // why the next reset happens; null: firmware asked for it
        public Action WakeUp;                   // set while the chip is in System OFF
        public Func<bool> WakesAlready;

        // the reason of the reset that is going on, whichever block asks first
        public string Why => ResetCause ?? (Machine.ClockSource.CurrentValue.Ticks == reasonAt ? reason : null);

        public void ReasonTaken(string why)
        {
            ResetCause = null;
            reason = why;
            reasonAt = Machine.ClockSource.CurrentValue.Ticks;
        }

        private string reason;
        private ulong reasonAt = ulong.MaxValue;

        public event Action<bool> Slept;        // the processor goes to sleep (true) or wakes
        public bool Asleep { get; private set; }

        public void WatchSleep()
        {
            if(!watched)
            {
                watched = true;
                foreach(var cpu in Machine.SystemBus.GetCPUs().OfType<TranslationCPU>())
                {
                    cpu.AddHookAtWfiStateChange(asleep =>
                    {
                        Asleep = asleep;
                        Slept?.Invoke(asleep);
                    });
                }
            }
        }

        public bool LowClock
        {
            get => lowClock;
            set
            {
                lowClock = value;
                LowClockChanged?.Invoke();
            }
        }

        private bool lowClock, watched;
        private bool running;
        private ulong current, armed;
        private long count;
        private readonly ClockEntry entry;
        private readonly SortedSet<NrfEvent> queue = new SortedSet<NrfEvent>(Comparer<NrfEvent>.Create((a, b) => a.At != b.At ? a.At.CompareTo(b.At) : a.Order.CompareTo(b.Order)));
        private readonly Dictionary<uint, INrfTasks> blocks = new Dictionary<uint, INrfTasks>();
        private static readonly Dictionary<string, JObject> files = new Dictionary<string, JObject>();
        private static readonly ConditionalWeakTable<IMachine, NrfChip> chips = new ConditionalWeakTable<IMachine, NrfChip>();
    }

    // ------------------------------------------------------------------------------------------------ one block's registers
    public sealed class NrfReg
    {
        public string Name;
        public uint Offset, Reset, Value;
        public uint Mask = 0xFFFFFFFF;          // the bits that exist
        public bool CanRead = true, CanWrite = true;
        public Func<uint> OnRead;
        public Action<uint, uint> OnWrite;      // old, new; the value is stored already
        public Dictionary<string, NrfField> Fields = new Dictionary<string, NrfField>();
    }

    public sealed class NrfField
    {
        public NrfReg Reg;
        public int At, Width;
        public uint Bits => Width >= 32 ? 0xFFFFFFFF : (1u << Width) - 1;

        public uint Value
        {
            get => (Reg.Value >> At) & Bits;
            set => Reg.Value = (Reg.Value & ~(Bits << At)) | ((value & Bits) << At);
        }

        public bool On => Value != 0;
    }

    public sealed class NrfTask
    {
        public string Name;
        public uint Offset;
        public Action Run;
        public NrfReg Subscribe;
        public int Order;                       // of tasks that arrive in one instant, lowest first
    }

    public sealed class NrfEventReg
    {
        public string Name;
        public uint Offset;
        public bool Flag;
        public ulong Since;                     // when it was set
        public NrfReg Publish;
        public List<(int Bit, NrfTask Task)> Shorts = new List<(int, NrfTask)>();
        public (int Group, uint Bit)[] Interrupts;
        public Action Cleared;
    }

    public sealed class NrfRegs : INrfTasks
    {
        public NrfRegs(IMachine machine, IPeripheral owner, string data, string block, GPIO[] irqs, bool place = true)
        {
            Chip = NrfChip.Of(machine, data);
            Owner = owner;
            Name = block;
            Irqs = irqs;
            layout = (JObject)Chip.Data["blocks"]?[block];
            if(layout == null)
            {
                throw new RecoverableException($"{data} has no block {block}");
            }
            Base = (uint)layout["base"];
            Options = (layout["options"] as JObject) ?? new JObject();
            slots = new object[Math.Max(0x400, ((JObject)layout["regs"]).Properties().Select(r => (int)r.Value[0] / 4 + 1).DefaultIfEmpty(0).Max())];
            foreach(var t in ((JObject)layout["tasks"]).Properties())
            {
                var task = new NrfTask { Name = t.Name, Offset = (uint)t.Value };
                Tasks[t.Name] = task;
                slots[task.Offset / 4] = task;
            }
            foreach(var e in ((JObject)layout["events"]).Properties())
            {
                var ev = new NrfEventReg { Name = e.Name, Offset = (uint)e.Value };
                Events[e.Name] = ev;
                slots[ev.Offset / 4] = ev;
            }
            foreach(var r in ((JObject)layout["regs"]).Properties())
            {
                var a = (JArray)r.Value;
                var reg = new NrfReg { Name = r.Name, Offset = (uint)a[0], Reset = (uint)(ulong)a[1], CanRead = (string)a[2] != "w", CanWrite = (string)a[2] != "r" };
                uint mask = 0;
                foreach(var f in ((JObject)a[3]).Properties())
                {
                    var field = new NrfField { Reg = reg, At = (int)f.Value[0], Width = (int)f.Value[1] };
                    reg.Fields[f.Name] = field;
                    mask |= field.Bits << field.At;
                }
                if(mask != 0)
                {
                    reg.Mask = mask | reg.Reset;
                }
                reg.Value = reg.Reset;
                Regs[r.Name] = reg;
                if(reg.Offset / 4 < slots.Length)
                {
                    slots[reg.Offset / 4] = reg;
                }
            }
            var groups = (JArray)layout["ints"] ?? new JArray();
            enables = new uint[groups.Count];
            lines = groups.Select(g => (int)(g["line"] ?? 0)).ToArray();
            level = new bool[irqs.Length];
            for(var i = 0; i < groups.Count; i++)
            {
                foreach(var k in new[] { "set", "clr", "inten", "pend" })
                {
                    if(groups[i][k] != null)
                    {
                        slots[(uint)groups[i][k] / 4] = new Inten { Group = i, Kind = k };
                    }
                }
                foreach(var b in ((JObject)groups[i]["bits"]).Properties())
                {
                    intMask[i] = (intMask.TryGetValue(i, out var m) ? m : 0) | (1u << (int)b.Value);
                }
            }
            foreach(var e in Events.Values)
            {
                e.Interrupts = Enumerable.Range(0, groups.Count).Where(i => groups[i]["bits"][e.Name] != null)
                    .Select(i => (i, 1u << (int)groups[i]["bits"][e.Name])).ToArray();
            }
            if(layout["shorts_at"] != null)
            {
                shorts = new NrfReg { Name = "SHORTS", Offset = (uint)layout["shorts_at"], Mask = 0 };
                slots[shorts.Offset / 4] = shorts;
                Regs["SHORTS"] = shorts;
                foreach(var s in ((JObject)layout["shorts"]).Properties())
                {
                    var bit = int.Parse(s.Name);
                    shorts.Mask |= 1u << bit;
                    Events[(string)s.Value[0]].Shorts.Add((bit, Tasks[(string)s.Value[1]]));
                }
            }
            foreach(var l in (layout["links"] as JObject)?.Properties() ?? Enumerable.Empty<JProperty>())
            {
                var reg = new NrfReg { Name = l.Name, Offset = (uint)l.Value, Mask = 0x800000FF };
                slots[reg.Offset / 4] = reg;
                if(l.Name.StartsWith("SUBSCRIBE_") && Tasks.TryGetValue(l.Name.Substring(10), out var task))
                {
                    task.Subscribe = reg;
                    reg.OnWrite = (_, __) => Chip.Listen(this, task);
                }
                else if(l.Name.StartsWith("PUBLISH_") && Events.TryGetValue(l.Name.Substring(8), out var ev))
                {
                    ev.Publish = reg;
                }
            }
            if(place)
            {
                Chip.Put(Base, this);
            }
        }

        public void Reset()
        {
            epoch++;
            foreach(var r in slots.OfType<NrfReg>().Concat(Regs.Values))
            {
                r.Value = r.Reset;
            }
            foreach(var e in Events.Values)
            {
                e.Flag = false;
            }
            Array.Clear(enables, 0, enables.Length);
            Update();
        }

        // ------------------------------------------------------------------ what a block says and asks
        public void On(string task, Action run, int order = 0)
        {
            if(Tasks.TryGetValue(task, out var t))
            {
                t.Run = run;
                t.Order = order;
            }
        }

        public void Event(string name)
        {
            if(Events.TryGetValue(name, out var e))         // not every chip has each of them
            {
                Event(e);
            }
        }

        // An event happens. flag: its register shows it; link: PPI sees it (RTC decides both by its own enables).
        public void Event(NrfEventReg e, bool flag = true, bool link = true)
        {
            if(Chip.Trace != null)
            {
                Chip.Note(Name, "EVENTS", e.Name);
            }
            if(flag && !e.Flag)
            {
                e.Flag = true;
                e.Since = Chip.Now;
            }
            if(shorts != null && shorts.Value != 0)
            {
                foreach(var s in e.Shorts)
                {
                    if((shorts.Value >> s.Bit & 1) != 0)
                    {
                        Do(s.Task);
                    }
                }
            }
            if(link)
            {
                if(e.Publish != null)
                {
                    if((e.Publish.Value & 0x80000000) != 0)
                    {
                        Domain?.Event(e.Publish.Value & 0xFF);
                    }
                }
                else
                {
                    Chip.Link?.Event(Base + e.Offset);
                }
            }
            if(flag && e.Interrupts.Any(i => (enables[i.Group] & i.Bit) != 0))
            {
                At(Chip.Now + Seen, Update);
            }
        }

        public void Do(NrfTask t)
        {
            if(Chip.Trace != null)
            {
                Chip.Note(Name, "TASKS", t.Name);
            }
            if(t.Run != null)
            {
                t.Run();
            }
            else
            {
                NotModelled($"task {t.Name}");
            }
        }

        public NrfReg Reg(string name)
        {
            return Regs.TryGetValue(name, out var r) ? r : new NrfReg { Name = name, Value = 0 };      // a chip without it
        }

        public bool Has(string name) => Regs.ContainsKey(name) || Tasks.ContainsKey(name) || Events.ContainsKey(name);

        public NrfField Field(string reg, string field)
        {
            return Regs.TryGetValue(reg, out var r) && r.Fields.TryGetValue(field, out var f) ? f : new NrfField { Reg = new NrfReg { Name = reg }, Width = 32 };
        }

        // run later, unless the block is reset before
        public NrfEvent At(ulong when, Action run)
        {
            var mine = epoch;
            return Chip.At(when, () =>
            {
                if(epoch == mine)
                {
                    run();
                }
            });
        }

        public NrfEvent After(ulong ps, Action run) => At(Chip.Now + ps, run);

        public double Option(string name, double otherwise) => Options[name] != null ? (double)Options[name] : otherwise;

        public ulong OptionPs(string name, double us) => (ulong)Math.Round(Option(name, us) * NrfChip.Us);

        public void NotModelled(string what)
        {
            if(told.Add(what))
            {
                Owner.Log(LogLevel.Warning, "{0}: {1} isn't modelled", Name, what);
            }
        }

        public bool Enabled(string ev) => Events.TryGetValue(ev, out var e) && e.Interrupts.Any(i => (enables[i.Group] & i.Bit) != 0);

        // ------------------------------------------------------------------ the bus
        public uint Read(long offset)
        {
            Chip.Sync();
            var s = offset >= 0 && offset / 4 < slots.Length ? slots[offset / 4] : null;
            switch(s)
            {
                case NrfReg r:
                    return !r.CanRead ? 0 : r.OnRead != null ? r.OnRead() : r.Value;
                case NrfEventReg e:
                    return e.Flag && Chip.Now >= e.Since + Seen ? 1u : 0u;
                case Inten i:
                    return i.Kind == "pend" ? Pending(i.Group) : enables[i.Group];
                case NrfTask _:
                    return 0;
                default:
                    Owner.LogUnhandledRead(offset);
                    return 0;
            }
        }

        public bool Knows(long offset) => offset >= 0 && offset / 4 < slots.Length && slots[offset / 4] != null;

        // the same, for a function that isn't switched on: registers it hasn't got are no fault
        public void WriteQuietly(long offset, uint value)
        {
            if(offset >= 0 && offset / 4 < slots.Length && slots[offset / 4] != null && !(slots[offset / 4] is NrfTask))
            {
                Write(offset, value);
            }
        }

        public void Write(long offset, uint value)
        {
            Chip.Sync();
            var s = offset >= 0 && offset / 4 < slots.Length ? slots[offset / 4] : null;
            switch(s)
            {
                case NrfReg r:
                    if(r.CanWrite)
                    {
                        var old = r.Value;
                        r.Value = value & r.Mask;
                        r.OnWrite?.Invoke(old, r.Value);
                    }
                    break;
                case NrfEventReg e:
                    e.Flag = (value & 1) != 0;
                    if(!e.Flag)
                    {
                        e.Cleared?.Invoke();
                    }
                    Update();
                    break;
                case Inten i when i.Kind == "pend":
                    break;
                case Inten i:
                    value &= intMask.TryGetValue(i.Group, out var m) ? m : 0xFFFFFFFF;
                    enables[i.Group] = i.Kind == "set" ? enables[i.Group] | value : i.Kind == "clr" ? enables[i.Group] & ~value : value;
                    EnablesChanged?.Invoke();
                    Update();
                    break;
                case NrfTask t:
                    if((value & 1) != 0)
                    {
                        Do(t);
                    }
                    break;
                default:
                    Owner.LogUnhandledWrite(offset, value);
                    break;
            }
        }

        public void Task(uint offset)
        {
            if(slots[offset / 4] is NrfTask t)
            {
                Do(t);
            }
            else
            {
                Owner.Log(LogLevel.Error, "{0}: a link asks for a task at 0x{1:X}, which is none", Name, offset);
            }
        }

        public int Order(uint offset) => (slots[offset / 4] as NrfTask)?.Order ?? 0;

        private uint Pending(int g)
        {
            var on = 0u;
            if(enables[g] != 0)
            {
                foreach(var e in Events.Values)
                {
                    if(e.Flag)
                    {
                        foreach(var i in e.Interrupts)
                        {
                            on |= i.Group == g ? enables[g] & i.Bit : 0;
                        }
                    }
                }
            }
            return on;
        }

        public void Update()
        {
            Array.Clear(level, 0, level.Length);
            for(var g = 0; g < enables.Length; g++)
            {
                if(lines[g] < level.Length)
                {
                    level[lines[g]] |= Pending(g) != 0;
                }
            }
            for(var i = 0; i < level.Length; i++)
            {
                Irqs[i].Set(level[i]);
            }
        }

        public long Size => (slots.Length + 0x3FF) / 0x400 * 0x1000;
        public readonly NrfChip Chip;
        public readonly IPeripheral Owner;
        public readonly string Name;
        public readonly uint Base;
        public readonly JObject Options;
        public readonly GPIO[] Irqs;
        public INrfLink Domain => Chip.Domains.TryGetValue(NrfChip.Region(Base), out var d) ? d : null;
        public Action EnablesChanged;
        public readonly Dictionary<string, NrfTask> Tasks = new Dictionary<string, NrfTask>();
        public readonly Dictionary<string, NrfEventReg> Events = new Dictionary<string, NrfEventReg>();
        public readonly Dictionary<string, NrfReg> Regs = new Dictionary<string, NrfReg>();

        // The processor sees an event, or gets its interrupt, two edges of the 16 MHz bus clock after it happened. What the event does over a link takes one, so a
        // handler that reads a captured time finds it there.
        private const ulong Seen = 2 * NrfChip.Tick16M;

        private int epoch;
        private readonly uint[] enables;
        private readonly int[] lines;           // which interrupt a group of enables belongs to
        private readonly bool[] level;
        private readonly Dictionary<int, uint> intMask = new Dictionary<int, uint>();
        private readonly NrfReg shorts;
        private readonly JObject layout;
        private readonly object[] slots;
        private readonly HashSet<string> told = new HashSet<string>();

        private sealed class Inten
        {
            public int Group;
            public string Kind;
        }
    }

    // a block that is nothing but registers on the bus
    [AllowedTranslations(AllowedTranslation.ByteToDoubleWord | AllowedTranslation.WordToDoubleWord)]
    public abstract class NrfBlock : IDoubleWordPeripheral, IKnownSize
    {
        protected NrfBlock(IMachine machine, string data, string block, bool place = true)
        {
            IRQ = new GPIO();
            IRQ1 = new GPIO();
            IRQ2 = new GPIO();
            IRQ3 = new GPIO();
            regs = new NrfRegs(machine, this, data, block, new[] { IRQ, IRQ1, IRQ2, IRQ3 }, place);
            chip = regs.Chip;
        }

        public virtual void Reset()
        {
            regs.Reset();
        }

        public virtual uint ReadDoubleWord(long offset) => regs.Read(offset);

        public virtual void WriteDoubleWord(long offset, uint value) => regs.Write(offset, value);

        public long Size => regs.Size;
        public GPIO IRQ { get; }
        public GPIO IRQ1 { get; }
        public GPIO IRQ2 { get; }
        public GPIO IRQ3 { get; }
        public NrfRegs Registers => regs;

        protected readonly NrfRegs regs;
        protected readonly NrfChip chip;
    }

    // ------------------------------------------------------------------------------------------------ links from events to tasks
    public class BoardmanNrfPpi : NrfBlock, INrfLink
    {
        public BoardmanNrfPpi(IMachine machine, string data, string block = "PPI") : base(machine, data, block)
        {
            chip.Link = this;
            chen = regs.Reg("CHEN");
            regs.Reg("CHENSET").OnRead = regs.Reg("CHENCLR").OnRead = () => chen.Value;
            regs.Reg("CHENSET").OnWrite = (_, v) => chen.Value |= v;
            regs.Reg("CHENCLR").OnWrite = (_, v) => chen.Value &= ~v;
            var all = new List<Channel>();
            for(var i = 0; regs.Has($"CH{i}.EEP"); i++)
            {
                all.Add(new Channel { Number = i, Event = regs.Reg($"CH{i}.EEP"), Task = regs.Reg($"CH{i}.TEP"), Fork = regs.Reg($"FORK{i}.TEP") });
            }
            foreach(var f in (regs.Options["fixed"] as JObject)?.Properties() ?? Enumerable.Empty<JProperty>())
            {
                var n = int.Parse(f.Name);
                all.Add(new Channel { Number = n, Event = Fixed((string)f.Value[0]), Task = Fixed((string)f.Value[1]), Fork = regs.Reg($"FORK{n}.TEP") });
            }
            channels = all.ToArray();
            foreach(var c in channels)
            {
                c.Event.OnWrite = (_, v) => Foreign(v);
            }
            for(var g = 0; regs.Has($"CHG{g}.EN"); g++)
            {
                var members = regs.Reg($"CHG{g}");
                regs.On($"CHG{g}.EN", () => chen.Value |= members.Value, 1);            // in one instant with DIS of the same channel, EN wins
                regs.On($"CHG{g}.DIS", () => chen.Value &= ~members.Value);
            }
        }

        private NrfReg Fixed(string name)       // "TIMER0.COMPARE0"
        {
            var dot = name.IndexOf('.');
            var b = chip.Data["blocks"][name.Substring(0, dot)];
            var what = name.Substring(dot + 1);
            return new NrfReg { Value = (uint)b["base"] + (uint)(b["events"][what] ?? b["tasks"][what]) };
        }

        // a class of Renode's own, on an address that no block of ours has, can be an event's source too
        private void Foreign(uint address)
        {
            var at = address & ~0xFFFu;
            if(address != 0 && !chip.Has(at) && foreign.Add(at) && chip.Machine.SystemBus.WhatPeripheralIsAt(address) is INRFEventProvider other)
            {
                other.EventTriggered += offset => Event(at + offset);
            }
        }

        public override void Reset()
        {
            base.Reset();
            waiting.Clear();
        }

        public void Event(uint address)
        {
            if(chen.Value == 0)
            {
                return;
            }
            foreach(var c in channels)
            {
                if(c.Event.Value == address && (chen.Value >> c.Number & 1) != 0)
                {
                    Later(c.Task.Value);
                    if(c.Fork.Value != 0)
                    {
                        Later(c.Fork.Value);
                    }
                }
            }
        }

        private void Later(uint task)
        {
            if(task == 0)
            {
                return;
            }
            var at = chip.NextEdge;
            if(!waiting.TryGetValue(at, out var list))
            {
                waiting[at] = list = new List<uint>();
                regs.At(at, () =>
                {
                    waiting.Remove(at);
                    foreach(var t in list.Distinct().OrderBy(chip.OrderOf))      // two events that meet give a task once
                    {
                        chip.RunTask(t);
                    }
                });
            }
            list.Add(task);
        }

        private readonly HashSet<uint> foreign = new HashSet<uint>();
        private readonly NrfReg chen;
        private readonly Channel[] channels;
        private readonly Dictionary<ulong, List<uint>> waiting = new Dictionary<ulong, List<uint>>();

        private struct Channel
        {
            public int Number;
            public NrfReg Event, Task, Fork;
        }
    }

    // ------------------------------------------------------------------------------------------------ TIMER
    public class BoardmanNrfTimer : NrfBlock
    {
        public BoardmanNrfTimer(IMachine machine, string data, string block) : base(machine, data, block)
        {
            n = (int)regs.Option("cc", 4);
            mhz = regs.Option("mhz", 16);
            cc = Enumerable.Range(0, n).Select(i => regs.Reg($"CC{i}")).ToArray();
            prescaler = regs.Field("PRESCALER", "PRESCALER");
            bitmode = regs.Field("BITMODE", "BITMODE");
            mode = regs.Field("MODE", "MODE");
            regs.On("START", () =>
            {
                if(!running)
                {
                    running = true;
                    from = chip.Now;
                    Plan();
                }
            });
            regs.On("STOP", () => Freeze(false), 1);
            regs.On("SHUTDOWN", () => Freeze(false), 1);
            regs.On("CLEAR", () =>
            {
                held = 0;
                from = chip.Now;
                Plan();
            }, 1);
            regs.On("COUNT", () =>
            {
                if(mode.Value != 0 && running)
                {
                    held = (held + 1) & Top;
                    Hit((uint)held);
                }
            });
            for(var i = 0; i < n; i++)
            {
                var j = i;
                regs.On($"CAPTURE{i}", () =>
                {
                    cc[j].Value = Count;
                    Plan();
                });
                cc[i].OnWrite = (_, __) => Plan();
            }
            regs.Reg("BITMODE").OnWrite = regs.Reg("PRESCALER").OnWrite = regs.Reg("MODE").OnWrite = (old, now) =>
            {
                if(running && old != now)
                {
                    this.Log(LogLevel.Warning, "{0}: BITMODE, PRESCALER and MODE may be changed only while the timer is stopped", regs.Name);
                }
                Plan();
            };
        }

        public override void Reset()
        {
            base.Reset();
            running = false;
            held = 0;
            plan = null;
        }

        public uint Count => (uint)((running && mode.Value == 0 ? held + (chip.Now - from) / Step : held) & Top);

        private void Freeze(bool clear)
        {
            held = clear ? 0 : Count;
            running = false;
            Plan();
        }

        private void Plan()
        {
            chip.Cancel(plan);
            plan = null;
            if(!running || mode.Value != 0)
            {
                return;
            }
            var passed = (chip.Now - from) / Step;
            var count = (held + passed) & Top;
            var best = ulong.MaxValue;
            foreach(var c in cc)
            {
                var d = (c.Value - count) & Top;           // a count that stands at CC already comes round once more
                best = Math.Min(best, d == 0 ? Top + 1 : d);
            }
            plan = regs.At(from + (passed + best) * Step, () =>
            {
                plan = null;
                var at = (uint)Count;
                Hit(at);
                if(plan == null)
                {
                    Plan();
                }
            });
        }

        private void Hit(uint count)
        {
            for(var i = 0; i < n; i++)
            {
                if((cc[i].Value & Top) == count)
                {
                    regs.Event($"COMPARE{i}");
                }
            }
        }

        private ulong Top => bitmode.Value == 0 ? 0xFFFFu : bitmode.Value == 1 ? 0xFFu : bitmode.Value == 2 ? 0xFFFFFFu : 0xFFFFFFFFu;
        private ulong Step => (ulong)(1000000 / mhz) << (int)Math.Min(prescaler.Value, 9);

        private bool running;
        private ulong held, from;
        private NrfEvent plan;
        private readonly int n;
        private readonly double mhz;
        private readonly NrfReg[] cc;
        private readonly NrfField prescaler, bitmode, mode;
    }

    // ------------------------------------------------------------------------------------------------ RTC
    // Counts edges of the 32768 Hz clock. A task acts at the first edge at least half a period away, so 15 to 46 us later. A compare value has to be at least two ahead
    // of the counter when it is written; one ahead may or may not fire on the chip, here it doesn't.
    public class BoardmanNrfRtc : NrfBlock
    {
        public BoardmanNrfRtc(IMachine machine, string data, string block) : base(machine, data, block)
        {
            n = (int)regs.Option("cc", 4);
            cc = Enumerable.Range(0, n).Select(i => regs.Reg($"CC{i}")).ToArray();
            tooLate = new ulong[n];
            evten = regs.Reg("EVTEN");
            regs.Reg("EVTENSET").OnRead = regs.Reg("EVTENCLR").OnRead = () => evten.Value;
            regs.Reg("EVTENSET").OnWrite = (_, v) => { evten.Value |= v; Plan(); };
            regs.Reg("EVTENCLR").OnWrite = (_, v) => { evten.Value &= ~v; Plan(); };
            evten.OnWrite = (_, __) => Plan();
            regs.EnablesChanged = Plan;
            regs.Reg("COUNTER").OnRead = () => Counter;
            var prescaler = regs.Reg("PRESCALER");
            prescaler.OnWrite = (old, _) =>
            {
                if(running)
                {
                    prescaler.Value = old;          // no effect while it runs
                }
            };
            regs.On("START", () => Later(() =>
            {
                if(!running)
                {
                    running = true;
                    period = regs.Reg("PRESCALER").Value + 1;
                    zero = Edge(chip.Now) - 1;
                    if(period == 1)
                    {
                        Hit();
                    }
                }
            }));
            regs.On("STOP", () => Later(() =>
            {
                held = Counter;
                running = false;
            }), 1);
            regs.On("CLEAR", () => Later(() => Set(0)));
            regs.On("TRIGOVRFLW", () => Later(() => Set(0xFFFFF0)));
            for(var i = 0; i < n; i++)
            {
                var j = i;
                cc[i].OnWrite = (_, v) =>
                {
                    tooLate[j] = running && ((v - Counter) & Top) <= 1 ? Edge(chip.Now) + 2 * period : 0;
                    Plan();
                };
            }
            chip.LowClockChanged += () =>
            {
                if(chip.LowClock)
                {
                    foreach(var w in waiting.ToArray())
                    {
                        Later(w);
                    }
                    waiting.Clear();
                }
            };
        }

        public override void Reset()
        {
            base.Reset();
            running = false;
            held = 0;
            plan = null;
            waiting.Clear();
            Array.Clear(tooLate, 0, n);
        }

        public uint Counter => running ? (uint)((held + (Edge(chip.Now) - zero) / period) & Top) : (uint)held;

        private void Set(uint value)
        {
            held = value;
            period = regs.Reg("PRESCALER").Value + 1;
            zero = Edge(chip.Now);
        }

        private void Later(Action act)
        {
            if(!chip.LowClock)
            {
                waiting.Add(act);           // nothing counts, and nothing happens, until the clock runs
                return;
            }
            regs.At(TimeOf(Edge(chip.Now + Half - 1) + 1), () =>
            {
                act();
                Plan();
            });
        }

        private void Plan()
        {
            chip.Cancel(plan);
            plan = null;
            if(!running)
            {
                return;
            }
            var edge = Edge(chip.Now);
            var steps = (edge - zero) / period;
            var count = (held + steps) & Top;
            var best = Top + 1 - count;                                     // the overflow
            foreach(var c in cc)
            {
                var d = (c.Value - count) & Top;
                best = Math.Min(best, d == 0 ? Top + 1 : d);
            }
            if(Wanted("TICK"))
            {
                best = 1;
            }
            plan = regs.At(TimeOf(zero + (steps + best) * period), () =>
            {
                plan = null;
                Hit();
                Plan();
            });
        }

        // the counter has just gone up
        private void Hit()
        {
            var now = Counter;
            Tell("TICK");
            if(now == 0)
            {
                Tell("OVRFLW");
            }
            for(var i = 0; i < n; i++)
            {
                if(cc[i].Value == now && !(tooLate[i] > Edge(chip.Now)))
                {
                    Tell($"COMPARE{i}");
                }
            }
        }

        private bool Wanted(string ev) => Routed(ev) || regs.Enabled(ev);
        private bool Routed(string ev) => evten.Fields.TryGetValue(ev, out var f) && f.On;

        private void Tell(string ev)
        {
            if(Wanted(ev))
            {
                regs.Event(regs.Events[ev], true, Routed(ev));
            }
        }

        // the number of the last edge at or before a time, and an edge's time: 1 s / 32768 = 244140625 / 8 ps
        private static ulong Edge(ulong ps) => ps * 8 / 244140625;
        private static ulong TimeOf(ulong edge) => (edge * 244140625 + 7) / 8;

        private bool running;
        private ulong held, zero, period = 1;
        private NrfEvent plan;
        private readonly int n;
        private readonly NrfReg evten;
        private readonly NrfReg[] cc;
        private readonly ulong[] tooLate;
        private readonly List<Action> waiting = new List<Action>();
        private const ulong Top = 0xFFFFFF;
        private const ulong Half = 15258789;
    }

    // ------------------------------------------------------------------------------------------------ CLOCK and POWER, one address
    // the block that people ask for a record of everything that happens in the chip
    public abstract class NrfTraced : NrfBlock
    {
        protected NrfTraced(IMachine machine, string data, string block) : base(machine, data, block)
        {
        }

        // every task and event of the chip from here on, with its time; WriteTrace: "nanoseconds name" lines
        public bool Trace
        {
            get => chip.Trace != null;
            set => chip.Trace = value ? new List<(ulong, string)>() : null;
        }

        public void WriteTrace(string file)
        {
            File.WriteAllLines(file, (chip.Trace ?? new List<(ulong At, string What)>()).Select(t => $"{t.At / 1000} {t.What}"));
        }
    }

    public class BoardmanNrfClockPower : NrfTraced
    {
        public BoardmanNrfClockPower(IMachine machine, string data, string block = "CLOCK") : base(machine, data, block)
        {
            this.machine = machine;
            hfStat = regs.Reg("HFCLKSTAT");
            lfStat = regs.Reg("LFCLKSTAT");
            regs.On("HFCLKSTART", () =>
            {
                if(regs.Reg("HFCLKRUN").Value != 0 && !chip.Crystal)
                {
                    return;                         // on its way already: a second start doesn't begin again
                }
                regs.Reg("HFCLKRUN").Value = 1;
                var mine = ++hf;
                regs.After(chip.Crystal ? NrfChip.Us : regs.OptionPs("hfxo_power_up_us", 104) + regs.Field("HFXODEBOUNCE", "HFXODEBOUNCE").Value * 16 * NrfChip.Us, () =>
                {
                    if(mine == hf)
                    {
                        chip.Crystal = true;
                        hfStat.Value = 0x10001;
                        regs.Event("HFCLKSTARTED");
                    }
                });
            });
            regs.On("HFCLKSTOP", () =>
            {
                hf++;
                chip.Crystal = false;
                regs.Reg("HFCLKRUN").Value = 0;
                hfStat.Value = 0x10000;
            });
            regs.On("LFCLKSTART", () =>
            {
                var source = regs.Reg("LFCLKSRC").Value & 3;
                // running already: nothing, unless another source was chosen. Nordic's own drivers start on the RC oscillator and then start the crystal this way.
                if(regs.Reg("LFCLKRUN").Value != 0 && regs.Reg("LFCLKSRCCOPY").Value == source)
                {
                    return;
                }
                regs.Reg("LFCLKRUN").Value = 1;
                regs.Reg("LFCLKSRCCOPY").Value = source;
                var mine = ++lf;
                if(source == 1)                 // while the crystal comes up, the RC oscillator is used
                {
                    regs.After(regs.OptionPs("lfrc_us", 600), () =>
                    {
                        if(mine == lf)
                        {
                            lfStat.Value = 0x10000;
                            chip.LowClock = true;
                        }
                    });
                }
                regs.After(source == 1 ? regs.OptionPs("lfxo_us", 250000) : regs.OptionPs("lfrc_us", 600), () =>
                {
                    if(mine == lf)
                    {
                        lfStat.Value = 0x10000 | source;
                        chip.LowClock = true;
                        regs.Event("LFCLKSTARTED");
                    }
                });
            });
            regs.On("LFCLKSTOP", () =>
            {
                lf++;
                regs.Reg("LFCLKRUN").Value = 0;
                lfStat.Value = 0;
                chip.LowClock = false;
            });
            regs.On("CAL", () =>
            {
                if(!chip.Crystal)
                {
                    this.Log(LogLevel.Warning, "CLOCK: calibration needs the 32 MHz crystal running");
                }
                regs.After(regs.OptionPs("cal_us", 16000), () => regs.Event("DONE"));
            });
            regs.On("CTSTART", () =>
            {
                var mine = ++ct;
                regs.After(NrfChip.Us * 31, () => regs.Event("CTSTARTED"));
                regs.After((ulong)Math.Max(regs.Reg("CTIV").Value, 1u) * 250000 * NrfChip.Us, () =>
                {
                    if(mine == ct)
                    {
                        regs.Event("CTTO");
                    }
                });
            });
            regs.On("CTSTOP", () =>
            {
                ct++;
                regs.After(NrfChip.Us * 31, () => regs.Event("CTSTOPPED"));
            });
            regs.On("CONSTLAT", () => { });
            regs.On("LOWPWR", () => { });
            var cause = regs.Reg("RESETREAS");
            cause.OnWrite = (old, v) => cause.Value = old & ~v;
            regs.Reg("SYSTEMOFF").OnWrite = (_, v) =>
            {
                if((v & 1) != 0)
                {
                    Off();
                }
            };
            regs.Reg("USBREGSTATUS").OnRead = () => (vbus ? 1u : 0) | (vbusReady ? 2u : 0);
            regs.Reg("MAINREGSTATUS").OnRead = () => HighVoltage ? 1u : 0;
            regs.Reg("POFCON").OnWrite = (_, v) =>
            {
                if((v & 1) != 0)
                {
                    regs.NotModelled("the power-fail warning (POFCON)");
                }
            };
            for(var i = 0; regs.Has($"RAM{i}.POWER"); i++)
            {
                var ram = regs.Reg($"RAM{i}.POWER");
                regs.Reg($"RAM{i}.POWERSET").OnWrite = (_, v) => ram.Value |= v;
                regs.Reg($"RAM{i}.POWERCLR").OnWrite = (_, v) => ram.Value &= ~v;
            }
        }

        public override uint ReadDoubleWord(long offset)
        {
            WatchSleep();
            return base.ReadDoubleWord(offset);
        }

        public override void WriteDoubleWord(long offset, uint value)
        {
            WatchSleep();
            base.WriteDoubleWord(offset, value);
        }

        private void WatchSleep()
        {
            if(!watching)
            {
                watching = true;
                chip.WatchSleep();
                chip.Slept += asleep => regs.Event(asleep ? "SLEEPENTER" : "SLEEPEXIT");
            }
        }

        public override void Reset()
        {
            var keep = regs.Reg("RESETREAS").Value;
            var retained = new[] { "GPREGRET", "GPREGRET2" }.ToDictionary(r => r, r => regs.Reg(r).Value);
            var why = chip.ResetCause ?? (started ? "SREQ" : null);
            chip.ReasonTaken(why);
            base.Reset();
            if(why != null)
            {
                regs.Reg("RESETREAS").Value = keep;
                if(regs.Reg("RESETREAS").Fields.TryGetValue(why, out var bit))
                {
                    bit.Value = 1;
                }
                if(why == "SREQ" || why == "LOCKUP" || why == "OFF")       // the register keeps its value only in these
                {
                    foreach(var r in retained)
                    {
                        regs.Reg(r.Key).Value = r.Value;
                    }
                }
            }
            started = true;
            hf++;
            lf++;
            ct++;
            chip.Crystal = false;
            chip.LowClock = false;
            off = false;
            if(vbus)
            {
                regs.At(chip.Now + NrfChip.Us, () => regs.Event("USBDETECTED"));
                regs.At(chip.Now + NrfChip.Us * 2, () => regs.Event("USBPWRRDY"));
            }
        }


        // USB power comes and goes (volts at VBUS)
        public void SetVbus(double volts)
        {
            var on = volts >= 4.35;
            if(on == vbus)
            {
                return;
            }
            vbus = chip.Vbus = on;
            vbusReady = false;
            regs.Event(on ? "USBDETECTED" : "USBREMOVED");
            if(on)
            {
                regs.After(regs.OptionPs("usb_ready_us", 1000), () =>
                {
                    vbusReady = vbus;
                    if(vbus)
                    {
                        regs.Event("USBPWRRDY");
                    }
                });
            }
            if(off && on)
            {
                Wake("VBUS");
            }
        }

        private void Off()
        {
            off = true;
            chip.WakeUp = () => Wake("OFF");
            this.Log(LogLevel.Info, "System OFF: a pin that wakes, USB power or a reset starts the chip again");
            foreach(var cpu in machine.SystemBus.GetCPUs())
            {
                cpu.IsHalted = true;
            }
            if(chip.WakesAlready != null && chip.WakesAlready())
            {
                Wake("OFF");
            }
        }

        private void Wake(string why)
        {
            if(!off)
            {
                return;
            }
            off = false;
            chip.WakeUp = null;
            chip.ResetCause = why;
            foreach(var cpu in machine.SystemBus.GetCPUs())
            {
                cpu.IsHalted = false;
            }
            machine.RequestReset();
        }

        public bool HighVoltage { get; set; }            // supplied through VDDH
        public bool IsOff => off;

        private bool vbus, vbusReady, off, watching, started = true;
        private int hf, lf, ct;
        private readonly NrfReg hfStat, lfStat;
        private readonly IMachine machine;
    }

    // ------------------------------------------------------------------------------------------------ small ones
    public class BoardmanNrfRng : NrfBlock
    {
        // The same seed gives the same numbers, so that a run can be repeated. They aren't random. Without a seed the first chip gets 1, the next 2 and so on: two
        // chips with the same numbers would give themselves the same address.
        public BoardmanNrfRng(IMachine machine, string data, string block = "RNG", int seed = 0) : base(machine, data, block)
        {
            this.seed = seed = seed == 0 ? ++made : seed;
            random = new Random(seed);
            regs.On("START", () =>
            {
                if(!running)
                {
                    running = true;
                    Next(regs.OptionPs("start_us", 128), ++run);
                }
            });
            regs.On("STOP", () =>
            {
                running = false;
                run++;
            }, 1);
        }

        public override void Reset()
        {
            base.Reset();
            running = false;
            run++;
        }

        private void Next(ulong first, int mine)
        {
            regs.After(first + (regs.Field("CONFIG", "DERCEN").On ? regs.OptionPs("corrected_us", 120) : regs.OptionPs("raw_us", 30)), () =>
            {
                if(mine != run)
                {
                    return;
                }
                regs.Reg("VALUE").Value = (uint)random.Next(256);
                regs.Event("VALRDY");
                if(mine == run)
                {
                    Next(0, mine);
                }
            });
        }

        public int Seed
        {
            get => seed;
            set => random = new Random(seed = value);
        }

        private int seed, run;
        private bool running;
        private Random random;
        private static int made;
    }

    public class BoardmanNrfTemp : NrfBlock
    {
        public BoardmanNrfTemp(IMachine machine, string data, string block = "TEMP") : base(machine, data, block)
        {
            regs.On("START", () =>
            {
                var mine = ++run;
                regs.After(regs.OptionPs("us", 36), () =>
                {
                    if(mine == run)
                    {
                        regs.Reg("TEMP").Value = (uint)(int)Math.Round(Temperature * 4);
                        regs.Event("DATARDY");
                    }
                });
            });
            regs.On("STOP", () => run++, 1);
        }

        public double Temperature { get; set; } = 25;
        private int run;
    }

    // The controller for a flash chip outside, with nothing connected to it: everything ends with READY, reads find ones.
    public class BoardmanNrfQspi : NrfBlock
    {
        public BoardmanNrfQspi(IMachine machine, string data, string block = "QSPI") : base(machine, data, block)
        {
            regs.On("ACTIVATE", () => Busy(regs.OptionPs("activate_us", 10)));
            regs.On("DEACTIVATE", () => { run++; regs.Reg("STATUS").Value &= ~Ready; }, 1);
            regs.On("READSTART", () =>
            {
                var ones = Enumerable.Repeat((byte)0xFF, (int)regs.Reg("READ.CNT").Value & ~3).ToArray();
                var to = regs.Reg("READ.DST").Value;
                Busy(Bytes(ones.Length), () => machine.SystemBus.WriteBytes(ones, to));
            });
            regs.On("WRITESTART", () => Busy(Bytes((int)regs.Reg("WRITE.CNT").Value)));
            regs.On("ERASESTART", () => Busy(Bytes(0)));
            regs.Reg("CINSTRCONF").OnWrite = (_, v) =>
            {
                regs.Reg("CINSTRDAT0").Value = regs.Reg("CINSTRDAT1").Value = 0xFFFFFFFF;
                Busy(Bytes((int)(v >> 8 & 0xF) - 1));
            };
        }

        private ulong Bytes(int data)               // opcode and three address bytes go first, over one wire
        {
            var divider = (regs.Reg("IFCONFIG1").Value >> 28) + 1;
            return (ulong)(data + 4) * 8 * divider * 31250;         // 32 MHz
        }

        private void Busy(ulong ps, Action end = null)
        {
            var mine = ++run;
            regs.Reg("STATUS").Value &= ~Ready;
            regs.After(ps, () =>
            {
                if(mine == run)
                {
                    end?.Invoke();
                    regs.Reg("STATUS").Value |= Ready;
                    regs.Event("READY");
                }
            });
        }

        private const uint Ready = 1 << 3;
        private int run;
    }

    public class BoardmanNrfEgu : NrfBlock
    {
        public BoardmanNrfEgu(IMachine machine, string data, string block) : base(machine, data, block)
        {
            foreach(var t in regs.Tasks.Keys.Where(t => t.StartsWith("TRIGGER")))
            {
                var ev = "TRIGGERED" + t.Substring(7);
                regs.On(t, () => regs.Event(ev));
            }
        }
    }

    public class BoardmanNrfEcb : NrfBlock
    {
        public BoardmanNrfEcb(IMachine machine, string data, string block = "ECB") : base(machine, data, block)
        {
            regs.On("STARTECB", () =>
            {
                if(busy)
                {
                    regs.Event("ERRORECB");
                    return;
                }
                busy = true;
                var mine = ++run;
                regs.After(regs.OptionPs("us", 7.2), () =>
                {
                    if(mine != run)
                    {
                        return;
                    }
                    var at = regs.Reg("ECBDATAPTR").Value;
                    var d = machine.SystemBus.ReadBytes(at, 32);
                    machine.SystemBus.WriteBytes(NrfAes.Block(d.Take(16).ToArray(), d.Skip(16).ToArray()), at + 32);
                    busy = false;
                    regs.Event("ENDECB");
                });
            });
            regs.On("STOPECB", () =>
            {
                if(busy)
                {
                    busy = false;
                    run++;
                    regs.Event("ERRORECB");
                }
            });
        }

        public override void Reset()
        {
            base.Reset();
            busy = false;
            run++;
        }

        private bool busy;
        private int run;
    }

    public static class NrfAes
    {
        public static byte[] Block(byte[] key, byte[] data)
        {
            using(var aes = Aes.Create())
            {
                aes.Key = key;
                return aes.EncryptEcb(data, PaddingMode.None);
            }
        }
    }

    public class BoardmanNrfWdt : NrfBlock
    {
        public BoardmanNrfWdt(IMachine machine, string data, string block = "WDT") : base(machine, data, block)
        {
            this.machine = machine;
            regs.On("START", () =>
            {
                if(running)
                {
                    return;
                }
                running = true;
                regs.Reg("RUNSTATUS").Value = 1;
                status = regs.Reg("RREN").Value;
                chip.LowClock = true;                 // it asks for the 32768 Hz clock by itself
                Load();
            });
            regs.Reg("REQSTATUS").OnRead = () => running ? status : regs.Reg("RREN").Value;
            foreach(var name in new[] { "CRV", "RREN", "CONFIG" })
            {
                var r = regs.Reg(name);
                r.OnWrite = (old, _) =>
                {
                    if(running)
                    {
                        r.Value = old;                // settings are locked once it runs
                    }
                };
            }
            for(var i = 0; i < 8; i++)
            {
                var bit = 1u << i;
                var r = regs.Reg($"RR{i}");
                r.OnWrite = (_, v) =>
                {
                    if(v == 0x6E524635 && running)
                    {
                        status &= ~bit;
                        if((status & regs.Reg("RREN").Value) == 0)
                        {
                            status = regs.Reg("RREN").Value;
                            Load();
                        }
                    }
                };
            }
        }

        private void Load()
        {
            if(!Counts && !watching)
            {
                watching = true;
                chip.WatchSleep();
                chip.Slept += asleep =>
                {
                    if(!running || Counts)
                    {
                        return;
                    }
                    if(asleep)
                    {
                        left = deadline > chip.Now ? deadline - chip.Now : 0;
                        run++;
                    }
                    else
                    {
                        Wait(left);
                    }
                };
            }
            Wait((ulong)(((double)regs.Reg("CRV").Value + 1) / 32768 * 1e12));
        }

        // CONFIG.SLEEP: it goes on while the processor sleeps
        private bool Counts => regs.Field("CONFIG", "SLEEP").On;

        private void Wait(ulong ps)
        {
            var mine = ++run;
            deadline = chip.Now + ps;
            regs.After(ps, () =>
            {
                if(mine != run)
                {
                    return;
                }
                regs.Event("TIMEOUT");
                regs.After(61035156, () =>          // two periods of 32768 Hz for the interrupt, then the reset
                {
                    biting = true;
                    chip.ResetCause = "DOG";
                    machine.RequestReset();
                });
            });
        }

        public override void Reset()
        {
            // a soft reset doesn't stop a running watchdog
            if(running && !biting && !(chip.Why is "DOG" or "RESETPIN" or "OFF"))
            {
                var kept = new[] { "CRV", "RREN", "CONFIG", "RUNSTATUS" }.ToDictionary(n => n, n => regs.Reg(n).Value);
                base.Reset();
                foreach(var k in kept)
                {
                    regs.Reg(k.Key).Value = k.Value;
                }
                Load();
                return;
            }
            biting = false;
            running = false;
            run++;
            base.Reset();
        }

        private bool running, biting, watching;
        private ulong deadline, left;
        private uint status;
        private int run;
        private readonly IMachine machine;
    }

    // Factory data: read-only words. Each simulated chip has its own device address, as real ones do.
    public class BoardmanNrfFicr : NrfBlock
    {
        public BoardmanNrfFicr(IMachine machine, string data, string block = "FICR", ulong deviceAddress = 0) : base(machine, data, block, false)
        {
            foreach(var v in (regs.Options["values"] as JObject)?.Properties() ?? Enumerable.Empty<JProperty>())
            {
                regs.Reg(v.Name).Reset = regs.Reg(v.Name).Value = (uint)(ulong)v.Value;
            }
            if(deviceAddress == 0)
            {
                deviceAddress = 0xC0B0A2D00000 + (ulong)(++made);
            }
            DeviceAddress = deviceAddress;
        }

        // words that Nordic's start-up code reads and the manual doesn't list: the recipe has them by address
        public override uint ReadDoubleWord(long offset)
        {
            var hidden = regs.Options["unlisted"]?["0x" + offset.ToString("X")];
            return hidden != null ? (uint)hidden : base.ReadDoubleWord(offset);
        }

        public override void WriteDoubleWord(long offset, uint value)
        {
            this.Log(LogLevel.Warning, "FICR can't be written");
        }

        public ulong DeviceAddress
        {
            get => regs.Reg(Low).Value | (ulong)regs.Reg(High).Value << 32;
            set
            {
                regs.Reg(Low).Reset = regs.Reg(Low).Value = (uint)value;
                regs.Reg(High).Reset = regs.Reg(High).Value = (uint)(value >> 32);
            }
        }

        private string Low => regs.Has("DEVICEADDR0") ? "DEVICEADDR0" : "BLE.ADDR0";
        private string High => regs.Has("DEVICEADDR1") ? "DEVICEADDR1" : "BLE.ADDR1";
        private static int made;
    }

    // ------------------------------------------------------------------------------------------------ functions that share one address
    public interface INrfFunction
    {
        NrfRegs Registers { get; }
        void Enable(bool on);
    }

    // One address, several functions, and the value in ENABLE says which. While none is on, a write goes to all of them, as drivers set up first and enable last.
    public abstract class NrfShared : NrfBlockBase, INrfTasks
    {
        protected NrfShared(IMachine machine, string data, string first, params (uint Code, INrfFunction Function)[] functions)
        {
            this.functions = functions;
            var chip = NrfChip.Of(machine, data);
            chip.Put(functions[0].Function.Registers.Base, this);
        }

        public override void Reset()
        {
            active = null;
            enable = 0;
            foreach(var f in functions)
            {
                f.Function.Enable(false);
                f.Function.Registers.Reset();
            }
        }

        public override uint ReadDoubleWord(long offset)
        {
            return offset == 0x500 ? enable : (active ?? functions.Select(f => f.Function).FirstOrDefault(f => f.Registers.Knows(offset)) ?? functions[0].Function).Registers.Read(offset);
        }

        public override void WriteDoubleWord(long offset, uint value)
        {
            if(offset == 0x500)
            {
                enable = value & 0xF;
                var next = functions.FirstOrDefault(f => f.Code == enable).Function;
                if(next == null && enable != 0)
                {
                    this.Log(LogLevel.Warning, "ENABLE = {0}: a function that isn't modelled", enable);
                }
                if(next != active)
                {
                    active?.Enable(false);
                    active = next;
                    active?.Enable(true);
                }
                return;
            }
            if(active != null)
            {
                active.Registers.Write(offset, value);
                return;
            }
            foreach(var f in functions)
            {
                if(offset >= 0x100)
                {
                    f.Function.Registers.WriteQuietly(offset, value);
                }
            }
        }

        public void Task(uint offset) => active?.Registers.Task(offset);
        public int Order(uint offset) => active?.Registers.Order(offset) ?? 0;

        private uint enable;
        private INrfFunction active;
        private readonly (uint Code, INrfFunction Function)[] functions;
    }

    [AllowedTranslations(AllowedTranslation.ByteToDoubleWord | AllowedTranslation.WordToDoubleWord)]
    public abstract class NrfBlockBase : IDoubleWordPeripheral, IKnownSize
    {
        public abstract void Reset();
        public abstract uint ReadDoubleWord(long offset);
        public abstract void WriteDoubleWord(long offset, uint value);
        public long Size => 0x1000;
    }
}

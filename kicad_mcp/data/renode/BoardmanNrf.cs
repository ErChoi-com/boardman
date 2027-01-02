//
// Nordic nRF chips, described as data: the register blocks come out of the maker's SVD (modelgen/nrf/layout.py), what the SVD doesn't say out of
// the chip's config (chips/configs), and this file holds only behaviour, written against names. A block never knows its chip or its addresses.
//
// What every block shares (NrfRegs): a task acts when 1 is written or a link fires it; an event sets its register, runs the shortcuts that are
// on, goes out to the links (PPI, or a DPPI channel where registers PUBLISH_* exist) and raises the interrupt while flag and enable are both set. Only
// firmware clears an event.
//
// Time (NrfChip): Renode runs other scheduled actions at the end of a time step (quantum), up to 100 us late. Here every
// event has its own time in picoseconds, kept in one queue per machine on the machine's clock source, and the processor is stopped there. So times
// don't depend on the step.
//
// Here is what every chip and every block is made of, and the switch for functions that share an address. Each block itself has a file of its own, BoardmanNrf<Block>.cs, that
// uses this one and says what else it needs by using it; the nRF54L's own ones are BoardmanNrf54<Block>.cs. Blocks meet over links (INrfLink), pins (NrfPins) and the bus.
// A project's own block is built on the same classes: docs/chip-configs.md.
// What isn't modelled is logged as a warning when firmware switches it on.
//
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.CompilerServices;

using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Time;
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
                    j = JObject.Parse(File.ReadAllText(data));
                    foreach(var part in (JArray)j["parts"] ?? new JArray())         // files of the blocks beside the main chip
                    {
                        ((JObject)j["blocks"]).Merge(JObject.Parse(File.ReadAllText(Path.Combine(Path.GetDirectoryName(data), (string)part)))["blocks"]);
                    }
                    files[data] = j;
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

    public abstract class NrfFunction : INrfFunction
    {
        protected NrfFunction(IMachine machine, string data, string block)
        {
            Line = new GPIO();
            Line.Connect(new Receiver(this), 0);
            owner = new Silent();
            regs = new NrfRegs(machine, owner, data, block, new[] { Line }, false);
            chip = regs.Chip;
            this.machine = machine;
        }

        public virtual void Enable(bool on)
        {
        }

        public NrfRegs Registers => regs;
        public GPIO Line { get; }
        public Action Out;

        protected readonly NrfRegs regs;
        protected readonly NrfChip chip;
        protected readonly IMachine machine;
        private readonly IPeripheral owner;

        private sealed class Silent : IPeripheral
        {
            public void Reset()
            {
            }
        }

        private sealed class Receiver : IGPIOReceiver
        {
            public Receiver(NrfFunction f)
            {
                this.f = f;
            }

            public void OnGPIO(int number, bool value) => f.Out?.Invoke();

            public void Reset()
            {
            }

            private readonly NrfFunction f;
        }
    }
}

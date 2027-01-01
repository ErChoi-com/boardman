//
// What Nordic's nRF54L chips have in place of older blocks: links by numbered channels (DPPI) with bridges between the chip's parts (PPIB), one clock that never stops
// (GRTC), memory that is written without erasing (RRAMC), clocks (CLOCK, POWER, RESET), and encryption that works along job lists (ECB, CCM, AAR, CRACEN).
//
// Written against the names in Nordic's SVD like BoardmanNrf.cs. The times that Nordic doesn't publish are options in the recipe, each marked there as an assumption.
//
using System;
using System.Collections.Generic;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Peripherals.Memory;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // Registers that hold what is written and do nothing in the simulation: access rules, trims, supply settings.
    public class BoardmanNrfPlain : NrfBlock
    {
        public BoardmanNrfPlain(IMachine machine, string data, string block) : base(machine, data, block)
        {
            foreach(var t in regs.Tasks.Keys)
            {
                regs.On(t, () => { });
            }
            foreach(var m in (regs.Options["follows"] as Newtonsoft.Json.Linq.JObject)?.Properties() ?? Enumerable.Empty<Newtonsoft.Json.Linq.JProperty>())
            {
                var source = regs.Reg((string)m.Value);
                regs.Reg(m.Name).OnRead = () => source.Value;
            }
            foreach(var m in (regs.Options["reads"] as Newtonsoft.Json.Linq.JObject)?.Properties() ?? Enumerable.Empty<Newtonsoft.Json.Linq.JProperty>())
            {
                var value = (uint)m.Value;
                regs.Reg(m.Name).OnRead = () => value;
            }
            if((string)regs.Options["off"] is string off)
            {
                regs.Reg(off).OnWrite = (_, v) =>
                {
                    if((v & 1) != 0)
                    {
                        this.Log(LogLevel.Warning, "System OFF isn't modelled on this chip: the processor stops for good");
                        foreach(var cpu in machine.SystemBus.GetCPUs().OfType<TranslationCPU>())
                        {
                            cpu.IsHalted = true;
                        }
                    }
                };
            }
        }
    }

    // One controller for each part of the chip. A task or event of a block is put on a channel by the block's own SUBSCRIBE and PUBLISH registers.
    public class BoardmanNrfDppi : NrfBlock, INrfLink
    {
        public BoardmanNrfDppi(IMachine machine, string data, string block) : base(machine, data, block)
        {
            region = NrfChip.Region(regs.Base);
            chip.Domains[region] = this;
            chen = regs.Reg("CHEN");
            regs.Reg("CHENSET").OnRead = regs.Reg("CHENCLR").OnRead = () => chen.Value;
            regs.Reg("CHENSET").OnWrite = (_, v) => chen.Value |= v;
            regs.Reg("CHENCLR").OnWrite = (_, v) => chen.Value &= ~v;
            for(var g = 0; regs.Has($"CHG{g}.EN"); g++)
            {
                var members = regs.Reg($"CHG{g}");
                regs.On($"CHG{g}.EN", () => chen.Value |= members.Value, 1);
                regs.On($"CHG{g}.DIS", () => chen.Value &= ~members.Value);
            }
        }

        public void Event(uint channel)
        {
            if((chen.Value >> (int)channel & 1) == 0)
            {
                return;
            }
            var at = chip.NextEdge;
            var first = !waiting.TryGetValue(at, out var list);
            if(first)
            {
                waiting[at] = list = new List<(NrfRegs, NrfTask)>();
            }
            foreach(var l in chip.Listeners(region, channel))
            {
                if(!list.Contains(l))
                {
                    list.Add(l);
                }
            }
            if(first)
            {
                regs.At(at, () =>
                {
                    waiting.Remove(at);
                    foreach(var (block, task) in list.OrderBy(t => t.Item2.Order))
                    {
                        block.Do(task);
                    }
                });
            }
        }

        public override void Reset()
        {
            base.Reset();
            waiting.Clear();
        }

        private readonly uint region;
        private readonly NrfReg chen;
        private readonly Dictionary<ulong, List<(NrfRegs, NrfTask)>> waiting = new Dictionary<ulong, List<(NrfRegs, NrfTask)>>();
    }

    // What one end is told to send, the other end receives, channel by channel.
    public class BoardmanNrfPpib : NrfBlock
    {
        public BoardmanNrfPpib(IMachine machine, string data, string block) : base(machine, data, block)
        {
            chip.Bridges[block] = regs;
            var other = (string)regs.Options["other_end"];
            for(var i = 0; regs.Has($"SEND{i}"); i++)
            {
                var n = i;
                regs.On($"SEND{i}", () =>
                {
                    if(chip.Bridges.TryGetValue(other, out var far))
                    {
                        far.Event($"RECEIVE{n}");
                    }
                });
            }
        }
    }

    // Microseconds since it was started, in 52 bits, with twelve compare registers. The slow clock that carries it through sleep isn't shown.
    public class BoardmanNrfGrtc : NrfBlock
    {
        public BoardmanNrfGrtc(IMachine machine, string data, string block = "GRTC") : base(machine, data, block)
        {
            regs.On("START", () =>
            {
                if(!running)
                {
                    running = true;
                    from = chip.Now - chip.Now % NrfChip.Us;
                    PlanAll();
                }
            });
            regs.On("STOP", () =>
            {
                held = Count;
                running = false;
                PlanAll();
            });
            regs.On("CLEAR", () =>
            {
                held = 0;
                from = chip.Now - chip.Now % NrfChip.Us;
                PlanAll();
            });
            regs.On("PWMSTART", () => regs.NotModelled("PWM"));
            regs.On("PWMSTOP", () => { });
            regs.Reg("MODE").OnWrite = (_, __) => PlanAll();
            for(var i = 0; regs.Has($"CC{i}.CCL"); i++)
            {
                var n = i;
                plans.Add(null);
                regs.On($"CAPTURE{n}", () =>
                {
                    Compare(n, false);
                    Set(n, Count);
                });
                regs.Reg($"CC{n}.CCL").OnWrite = (_, __) => Compare(n, false);
                regs.Reg($"CC{n}.CCH").OnWrite = (_, __) => Compare(n, true);
                regs.Reg($"CC{n}.CCEN").OnWrite = (_, v) => Compare(n, (v & 1) != 0);
                regs.Reg($"CC{n}.CCADD").OnWrite = (_, v) =>
                {
                    Set(n, ((v & 0x80000000) != 0 ? At(n) : Count) + (v & 0x7FFFFFFF));
                    Compare(n, true);
                };
            }
            for(var i = 0; regs.Has($"SYSCOUNTER{i}.SYSCOUNTERL"); i++)
            {
                var high = 0u;
                var wrapped = false;
                regs.Reg($"SYSCOUNTER{i}.SYSCOUNTERL").OnRead = () =>
                {
                    var now = Count;
                    high = (uint)(now >> 32);
                    wrapped = true;
                    return (uint)now;
                };
                regs.Reg($"SYSCOUNTER{i}.SYSCOUNTERH").OnRead = () =>
                {
                    var now = (uint)(Count >> 32);
                    return now | (wrapped && now != high ? 0x80000000 : 0) | (Counts ? 0 : 0x40000000u);
                };
            }
            regs.Reg("STATUS.LFTIMER").OnRead = () => 1;
        }

        public override void Reset()
        {
            base.Reset();
            running = false;
            held = 0;
            for(var i = 0; i < plans.Count; i++)
            {
                plans[i] = null;
            }
        }

        public ulong Count => (running ? held + (chip.Now - from) / NrfChip.Us : held) & Top;

        private bool Counts => running && (regs.Reg("MODE").Value & 2) != 0;

        private ulong At(int n) => (ulong)regs.Reg($"CC{n}.CCH").Value << 32 | regs.Reg($"CC{n}.CCL").Value;

        private void Set(int n, ulong value)
        {
            regs.Reg($"CC{n}.CCL").Value = (uint)value;
            regs.Reg($"CC{n}.CCH").Value = (uint)((value & Top) >> 32);
        }

        private void Compare(int n, bool on)
        {
            var en = regs.Reg($"CC{n}.CCEN");
            en.Value = on ? 1u : 0;
            Plan(n);
        }

        private void PlanAll()
        {
            for(var i = 0; i < plans.Count; i++)
            {
                Plan(i);
            }
        }

        private void Plan(int n)
        {
            chip.Cancel(plans[n]);
            plans[n] = null;
            if(!Counts || regs.Reg($"CC{n}.CCEN").Value == 0)
            {
                return;
            }
            var at = At(n);
            if(at <= Count)                          // a time that has passed already counts as reached
            {
                Reached(n);
                return;
            }
            var ticks = at - held;
            if(ticks > ulong.MaxValue / 2 / NrfChip.Us - from / NrfChip.Us)
            {
                return;
            }
            plans[n] = regs.At(from + ticks * NrfChip.Us, () =>
            {
                plans[n] = null;
                Reached(n);
            });
        }

        private void Reached(int n)
        {
            var again = n == 0 ? regs.Reg("INTERVAL").Value : 0;
            if(again != 0)
            {
                Set(n, At(n) + again);
                regs.Event($"COMPARE{n}");
                plans[n] = regs.At(from + (At(n) - held) * NrfChip.Us, () => Reached(n));
                return;
            }
            regs.Reg($"CC{n}.CCEN").Value = 0;
            regs.Event($"COMPARE{n}");
        }

        private const ulong Top = (1ul << 52) - 1;
        private bool running;
        private ulong held, from;
        private readonly List<NrfEvent> plans = new List<NrfEvent>();
    }

    // Writes are words of any size, over whatever was there, and only while CONFIG.WEN is set. A line of 16 bytes goes to the cells at once or from the write buffer.
    public class BoardmanNrfRramc : NrfBlock, INrfMemoryGuard
    {
        public BoardmanNrfRramc(IMachine machine, string data, string block = "RRAMC") : base(machine, data, block)
        {
            this.machine = machine;
            regs.Reg("READY").OnRead = () => chip.Now >= ready ? 1u : 0;
            regs.Reg("READYNEXT").OnRead = () => Buffered || chip.Now >= ready ? 1u : 0;
            regs.Reg("BUFSTATUS.WRITEBUFEMPTY").OnRead = () => waiting.Count == 0 ? 1u : 0;
            regs.Reg("CONFIG").OnWrite = (_, v) =>
            {
                Flash?.OverTheBus((v & 1) != 0);
                if((v & 1) == 0 || !Buffered)
                {
                    Commit();
                }
            };
            regs.Reg("ERASE.ERASEALL").OnWrite = (_, v) =>
            {
                if((v & 1) != 0 && (regs.Reg("CONFIG").Value & 1) != 0)
                {
                    Flash?.Fill(0, (uint)Flash.Size);
                    Take(regs.Option("erase_all_us", 300000));
                }
            };
            regs.On("COMMITWRITEBUF", Commit);
            regs.On("CLRWRITEBUF", () => waiting.Clear());
            regs.On("WAKEUP", () => regs.Event("WOKENUP"));
        }

        public BoardmanNrfFlash Flash { get; set; }

        public bool Write(uint old, uint value, int bytes, string where, out uint kept)
        {
            kept = old;
            if((regs.Reg("CONFIG").Value & 1) == 0)
            {
                this.Log(LogLevel.Warning, "{0}: written without CONFIG.WEN, nothing changes", where);
                regs.Event("ACCESSERROR");
                return false;
            }
            kept = value;                                // a reader finds the new data at once, from the buffer or from the cells
            waiting.Add(where.Substring(0, where.Length - 1));
            if(!Buffered || waiting.Count > regs.Field("CONFIG", "WRITEBUFSIZE").Value)
            {
                Commit();
            }
            return true;
        }

        public override void Reset()
        {
            base.Reset();
            ready = 0;
            waiting.Clear();
            Flash?.OverTheBus(false);
        }

        private bool Buffered => regs.Field("CONFIG", "WRITEBUFSIZE").Value != 0;

        private void Commit()
        {
            if(waiting.Count != 0)
            {
                Take(regs.Option("line_us", 22) * waiting.Count);
                waiting.Clear();
            }
        }

        private void Take(double us)
        {
            ready = Math.Max(ready, chip.Now) + (ulong)(us * NrfChip.Us);
            var mine = ready;
            regs.At(ready, () =>
            {
                if(mine == ready)
                {
                    regs.Event("READY");
                }
            });
        }

        private ulong ready;
        private readonly HashSet<string> waiting = new HashSet<string>();       // lines of 16 bytes
        private readonly IMachine machine;
    }

    public class BoardmanNrf54Clock : NrfTraced
    {
        public BoardmanNrf54Clock(IMachine machine, string data, string block = "CLOCK") : base(machine, data, block)
        {
            Start("XO", "XOSTARTED", regs.OptionPs("xo_us", 400), on => chip.Crystal = on);
            Start("PLL", "PLLSTARTED", regs.OptionPs("pll_us", 10), _ => { });
            Start("LFCLK", "LFCLKSTARTED", 0, on => chip.LowClock = on);
            regs.On("XOTUNE", () => regs.After(regs.OptionPs("tune_us", 1000), () => regs.Event("XOTUNED")));
            regs.On("XOTUNEABORT", () => { });
            regs.On("CAL", () => regs.After(regs.OptionPs("cal_us", 16000), () => regs.Event("DONE")));
            regs.On("CONSTLAT", () => regs.Reg("CONSTLATSTAT").Value = 1);
            regs.On("LOWPWR", () => regs.Reg("CONSTLATSTAT").Value = 0);
            regs.Reg("RESETREAS").OnWrite = (old, v) => regs.Reg("RESETREAS").Value = reason = old & ~v;
        }

        public override void Reset()
        {
            var why = chip.Why;
            chip.ReasonTaken(why);
            var kept = new[] { "GPREGRET0", "GPREGRET1" }.Select(n => (n, regs.Reg(n).Value)).ToArray();
            base.Reset();
            foreach(var k in kept)
            {
                regs.Reg(k.n).Value = k.Value;
            }
            chip.Crystal = chip.LowClock = false;
            reason |= started ? (why == null ? regs.Field("RESETREAS", "SREQ") : why == "dog" ? regs.Field("RESETREAS", "DOG0") : regs.Field("RESETREAS", "RESETPIN")) is NrfField f ? 1u << f.At : 0 : 0;
            regs.Reg("RESETREAS").Value = reason;
            started = true;
        }

        private void Start(string what, string ev, ulong ps, Action<bool> tell)
        {
            var mine = 0;
            regs.On($"{what}START", () =>
            {
                var run = ++mine;
                regs.Reg($"{what}.RUN").Value = 1;
                if(what == "LFCLK")
                {
                    regs.Reg("LFCLK.SRCCOPY").Value = regs.Reg("LFCLK.SRC").Value;
                    ps = regs.OptionPs(regs.Reg("LFCLK.SRC").Value == 1 ? "lfxo_us" : "lfrc_us", 600);
                }
                var same = what != "LFCLK" || regs.Field("LFCLK.STAT", "SRC").Value == regs.Reg("LFCLK.SRC").Value;         // another source takes over when it's ready
                regs.After(regs.Field($"{what}.STAT", "STATE").On && same ? NrfChip.Tick16M : ps, () =>
                {
                    if(run == mine)
                    {
                        regs.Field($"{what}.STAT", "STATE").Value = 1;
                        if(what == "LFCLK")
                        {
                            regs.Field("LFCLK.STAT", "SRC").Value = regs.Reg("LFCLK.SRCCOPY").Value;
                        }
                        tell(true);
                        regs.Event(ev);
                    }
                });
            });
            regs.On($"{what}STOP", () =>
            {
                mine++;
                regs.Reg($"{what}.RUN").Value = 0;
                regs.Field($"{what}.STAT", "STATE").Value = 0;
                tell(false);
            }, 1);
        }

        private uint reason;
        private bool started;
    }

    // ------------------------------------------------------------------------------------------------ encryption along job lists
    // A list of jobs, each a pointer, a length of 24 bits and a mark, up to a pointer of 0.
    public sealed class NrfJobs
    {
        public NrfJobs(IMachine machine, uint list)
        {
            bus = machine.SystemBus;
            next = list;
        }

        // A block reads its list a moment after START. Programs rely on that: a compiler may put the last words of a list after the store that starts the block.
        public static void Soon(NrfRegs regs, Action run) => regs.After(regs.OptionPs("fetch_us", 0.25), run);

        // some bytes out of the list, over the jobs' borders
        public byte[] Take(int n)
        {
            var o = new List<byte>();
            while(o.Count < n)
            {
                if(left == 0 && !Job())
                {
                    return null;
                }
                var some = Math.Min(left, n - o.Count);
                o.AddRange(bus.ReadBytes(at, some));
                at += (uint)some;
                left -= some;
            }
            return o.ToArray();
        }

        // into the next job or jobs; false when they end before the data
        public bool Write(byte[] data, bool fresh = true)
        {
            if(fresh)
            {
                left = 0;
            }
            var done = 0;
            while(done < data.Length)
            {
                if(left == 0 && !Job())
                {
                    return false;
                }
                var some = Math.Min(left, data.Length - done);
                bus.WriteBytes(data.Skip(done).Take(some).ToArray(), at);
                at += (uint)some;
                left -= some;
                done += some;
            }
            return true;
        }

        // all of one field: the jobs up to where the mark changes
        public byte[] Field(int n)
        {
            left = 0;
            return n == 0 ? new byte[0] : Take(n);
        }

        private bool Job()
        {
            do
            {
                at = bus.ReadDoubleWord(next);
                if(at == 0)
                {
                    return false;
                }
                left = (int)(bus.ReadDoubleWord(next + 4) & 0xFFFFFF);
                next += 8;
            }
            while(left == 0);
            return true;
        }

        private uint next, at;
        private int left;
        private readonly IBusController bus;
    }

    public static class NrfCipher
    {
        // The key and nonce registers hold the last byte first.
        public static byte[] Backwards(NrfRegs regs, string name, int bytes)
        {
            return Enumerable.Range(0, bytes).Select(i => (byte)(regs.Reg($"{name}{i / 4}").Value >> i % 4 * 8)).Reverse().ToArray();
        }

        // RFC 3610 with a length of two bytes
        public static byte[] Ccm(byte[] key, byte[] nonce, byte[] a, byte[] m, int mac, bool encrypt, out bool good)
        {
            var body = encrypt ? m : m.Take(m.Length - mac).ToArray();
            var other = new byte[body.Length];
            for(var i = 0; i < body.Length; i += 16)
            {
                var s = NrfAes.Block(key, Counter(1, nonce, i / 16 + 1));
                for(var j = i; j < Math.Min(body.Length, i + 16); j++)
                {
                    other[j] = (byte)(body[j] ^ s[j - i]);
                }
            }
            var plain = encrypt ? body : other;
            var flags = (byte)((a.Length > 0 ? 0x40 : 0) | (mac > 0 ? (mac - 2) / 2 << 3 : 0) | 1);
            var x = NrfAes.Block(key, Counter(flags, nonce, plain.Length));
            var lead = a.Length == 0 ? new byte[0] : new[] { (byte)(a.Length >> 8), (byte)a.Length }.Concat(a).ToArray();
            foreach(var part in new[] { lead, plain })
            {
                for(var i = 0; i < part.Length; i += 16)
                {
                    for(var j = i; j < Math.Min(i + 16, part.Length); j++)
                    {
                        x[j - i] ^= part[j];
                    }
                    x = NrfAes.Block(key, x);
                }
            }
            var s0 = NrfAes.Block(key, Counter(1, nonce, 0));
            var tag = Enumerable.Range(0, mac).Select(i => (byte)(x[i] ^ s0[i])).ToArray();
            good = encrypt || tag.SequenceEqual(m.Skip(body.Length));
            return encrypt ? other.Concat(tag).ToArray() : other;
        }

        private static byte[] Counter(byte flags, byte[] nonce, int n)
        {
            return new[] { flags }.Concat(nonce).Concat(new[] { (byte)(n >> 8), (byte)n }).ToArray();
        }
    }

    public class BoardmanNrf54Ecb : NrfBlock
    {
        public BoardmanNrf54Ecb(IMachine machine, string data, string block) : base(machine, data, block)
        {
            regs.On("START", () =>
            {
                if(busy)
                {
                    Abort();
                    return;
                }
                busy = true;
                regs.Reg("ERRORSTATUS").Value = 0;
                var mine = ++run;
                NrfJobs.Soon(regs, () =>
                {
                    if(mine != run)
                    {
                        return;
                    }
                    var key = NrfCipher.Backwards(regs, "KEY.VALUE", 16);
                    var from = new NrfJobs(machine, regs.Reg("IN.PTR").Value);
                    var to = new NrfJobs(machine, regs.Reg("OUT.PTR").Value);
                    var error = 0u;
                    var blocks = 0;
                    for(var first = true; ; first = false)
                    {
                        var b = from.Take(16);
                        if(b == null)
                        {
                            error = first ? 1u : 0;              // PrematureInptrEnd
                            break;
                        }
                        blocks++;
                        if(!to.Write(NrfAes.Block(key, b), false))
                        {
                            error = 2;
                            break;
                        }
                    }
                    regs.After(regs.OptionPs("block_us", 0.5) * (ulong)Math.Max(1, blocks), () =>
                    {
                        if(mine == run)
                        {
                            busy = false;
                            regs.Reg("ERRORSTATUS").Value = error;
                            regs.Event(error == 0 ? "END" : "ERROR");
                        }
                    });
                });
            });
            regs.On("STOP", () =>
            {
                if(busy)
                {
                    Abort();
                }
            }, 1);
        }

        public override void Reset()
        {
            base.Reset();
            busy = false;
        }

        private void Abort()
        {
            run++;
            busy = false;
            regs.Reg("ERRORSTATUS").Value = 3;
            regs.Event("ERROR");
        }

        private bool busy;
        private int run;
    }

    // CCM and AAR have one address; ENABLE says which of them is there.
    public class BoardmanNrf54CcmAar : NrfShared
    {
        public BoardmanNrf54CcmAar(IMachine machine, string data, string ccm, string aar) : this(machine, data, ccm, new Nrf54Ccm(machine, data, ccm), new Nrf54Aar(machine, data, aar))
        {
        }

        private BoardmanNrf54CcmAar(IMachine machine, string data, string block, NrfFunction ccm, NrfFunction aar) : base(machine, data, block, (2, ccm), (3, aar))
        {
            IRQ = new GPIO();
            ccm.Out = aar.Out = () => IRQ.Set(ccm.Line.IsSet || aar.Line.IsSet);
        }

        public GPIO IRQ { get; }
    }

    public sealed class Nrf54Ccm : NrfFunction
    {
        public Nrf54Ccm(IMachine machine, string data, string block) : base(machine, data, block)
        {
            regs.On("START", () =>
            {
                var mine = ++run;
                NrfJobs.Soon(regs, () =>
                {
                    if(mine != run)
                    {
                        return;
                    }
                    var error = Work(out var bytes);
                    regs.Reg("ERRORSTATUS").Value = (uint)Math.Max(error, 0);
                    // the result is in memory at once, as the radio may send its beginning while the end is still being worked on
                    regs.After((ulong)(regs.Option("block_us", 0.5) * (2 + (bytes + 15) / 16) * NrfChip.Us), () =>
                    {
                        if(mine == run)
                        {
                            regs.Event(error == 0 ? "END" : "ERROR");
                        }
                    });
                });
            });
            regs.On("STOP", () => run++, 1);
            regs.On("RATEOVERRIDE", () => { });
        }

        public override void Enable(bool on)
        {
            run++;
        }

        private int Work(out int bytes)
        {
            bytes = 0;
            regs.Reg("MACSTATUS").Value = 0;
            var from = new NrfJobs(machine, regs.Reg("IN.PTR").Value);
            var to = new NrfJobs(machine, regs.Reg("OUT.PTR").Value);
            var la = from.Field(2);
            var lm = la == null ? null : from.Field(2);
            if(lm == null)
            {
                return 1;
            }
            var a = from.Field(la[0] | la[1] << 8);
            var n = bytes = lm[0] | lm[1] << 8;
            var m = a == null ? null : from.Field(n);
            if(m == null)
            {
                return 1;
            }
            var code = (int)regs.Field("MODE", "MACLEN").Value;
            var mac = code == 0 ? 0 : 2 + 2 * code;
            var encrypt = regs.Field("MODE", "MODE").Value == 0;
            var ble = regs.Field("MODE", "PROTOCOL").Value == 0;
            var o = new byte[0];
            var error = 0;
            if(n != 0 || !ble && a.Length != 0)                      // an empty Bluetooth packet stays as it is
            {
                if(!encrypt && n < mac + (ble ? 1 : 0))
                {
                    return ble ? 0 : -1;
                }
                var check = a.ToArray();
                if(check.Length > 0)
                {
                    check[0] &= (byte)regs.Reg("ADATAMASK").Value;
                }
                o = NrfCipher.Ccm(NrfCipher.Backwards(regs, "KEY.VALUE", 16), NrfCipher.Backwards(regs, "NONCE.VALUE", 13), check, m, mac, encrypt, out var good);
                regs.Reg("MACSTATUS").Value = !encrypt && good ? 1u : 0;
            }
            else if(!encrypt)
            {
                error = -1;
            }
            return to.Write(la) && to.Write(new[] { (byte)o.Length, (byte)(o.Length >> 8) }) && (a.Length == 0 || to.Write(a)) && (o.Length == 0 || to.Write(o)) ? error : 2;
        }

        private int run;
    }

    public sealed class Nrf54Aar : NrfFunction
    {
        public Nrf54Aar(IMachine machine, string data, string block) : base(machine, data, block)
        {
            regs.On("START", () =>
            {
                if(busy)
                {
                    return;
                }
                var mine = ++run;
                busy = true;
                NrfJobs.Soon(regs, () =>
                {
                    if(mine != run)
                    {
                        return;
                    }
                    var error = Work(out var keys);
                    regs.Reg("ERRORSTATUS").Value = error;
                    regs.After((ulong)((regs.Option("start_us", 0.3) + keys * regs.Option("key_us", 0.3)) * NrfChip.Us), () =>
                    {
                        if(mine != run)
                        {
                            return;
                        }
                        busy = false;
                        if(error != 0)
                        {
                            regs.Event("ERROR");
                            return;
                        }
                        regs.Event(regs.Reg("OUT.AMOUNT").Value > 0 ? "RESOLVED" : "NOTRESOLVED");
                        regs.Event("END");
                    });
                });
            });
            regs.On("STOP", () =>
            {
                run++;
                if(busy)
                {
                    busy = false;
                    regs.Event("ERROR");
                }
            }, 1);
        }

        public override void Enable(bool on)
        {
            run++;
            busy = false;
        }

        private uint Work(out int keys)
        {
            keys = 0;
            regs.Reg("OUT.AMOUNT").Value = 0;
            var from = new NrfJobs(machine, regs.Reg("IN.PTR").Value);
            var to = new NrfJobs(machine, regs.Reg("OUT.PTR").Value);
            var hash = from.Field(3);
            var random = hash == null ? null : from.Field(3);
            if(random == null)
            {
                return 1;
            }
            var block = new byte[16];
            for(var i = 0; i < 3; i++)
            {
                block[15 - i] = random[i];
            }
            for(var found = 0u; found < regs.Reg("MAXRESOLVED").Value; keys++)
            {
                var key = from.Take(16);
                if(key == null)
                {
                    break;
                }
                var h = NrfAes.Block(key, block);
                if(h[15] == hash[0] && h[14] == hash[1] && h[13] == hash[2])
                {
                    found++;
                    regs.Reg("OUT.AMOUNT").Value = 2 * found;
                    if(!to.Write(new[] { (byte)keys, (byte)(keys >> 8) }, false))
                    {
                        return 2;
                    }
                }
            }
            return 0;
        }

        private bool busy;
        private int run;
    }

    // The random numbers and the AES engine of the crypto block; its other engines and the public-key part aren't modelled.
    public class BoardmanNrfCracen : NrfBlock
    {
        public BoardmanNrfCracen(IMachine machine, string data, string block = "CRACENCORE") : base(machine, data, block)
        {
            random = new Random(++made);
            var control = regs.Reg("RNGCONTROL.CONTROL");
            control.OnWrite = (old, v) =>
            {
                if(regs.Field("RNGCONTROL.CONTROL", "SOFTRST").On || (v & 1) == 0)
                {
                    since = ulong.MaxValue;
                }
                else if((old & 1) == 0 || since == ulong.MaxValue)
                {
                    since = chip.Now + regs.OptionPs("random_start_us", 50);
                    taken = 0;
                }
            };
            regs.Reg("RNGCONTROL.FIFOLEVEL").OnRead = () => Level;
            regs.Reg("RNGCONTROL.STATUS").OnRead = () =>
            {
                var s = regs.Field("RNGCONTROL.STATUS", "STATE");
                s.Value = since == ulong.MaxValue ? 0u : chip.Now < since ? 1u : Level < Depth ? 4u : 2;
                return s.Reg.Value;
            };
            for(var i = 0; regs.Has($"RNGCONTROL.FIFO{i}"); i++)
            {
                regs.Reg($"RNGCONTROL.FIFO{i}").OnRead = () =>
                {
                    if(Level == 0)
                    {
                        return 0;
                    }
                    taken++;
                    return (uint)random.NextInt64(1L << 32);
                };
            }
            regs.Reg("CRYPTMSTRDMA.START").OnWrite = (_, v) =>
            {
                if((v & 1) != 0 && (v & 2) != 0)
                {
                    Work(machine);
                }
            };
            regs.Reg("CRYPTMSTRDMA.CONFIG").OnWrite = (_, v) =>
            {
                if((v & 16) != 0)
                {
                    regs.Reg("CRYPTMSTRDMA.INTSTATRAW").Value = 0;
                }
            };
            regs.Reg("CRYPTMSTRDMA.INTSTATCLR").OnWrite = (_, v) => regs.Reg("CRYPTMSTRDMA.INTSTATRAW").Value &= ~v;
        }

        public override void Reset()
        {
            base.Reset();
            since = ulong.MaxValue;
        }

        private uint Level
        {
            get
            {
                if(since == ulong.MaxValue || chip.Now < since)
                {
                    return 0;
                }
                var made = Depth + (chip.Now - since) / regs.OptionPs("random_word_us", 5);
                taken = Math.Max(taken, made - Depth);              // a full store takes no more
                return (uint)(made - taken);
            }
        }

        // descriptors of four words: where, the next one, how much, and what it is for the engine
        private void Work(IMachine machine)
        {
            var bus = machine.SystemBus;
            byte[] key = null;
            var mode = 0u;
            var o = new List<byte>();
            for(var at = regs.Reg("CRYPTMSTRDMA.FETCHADDRLSB").Value; at > 1;)
            {
                var d = Enumerable.Range(0, 4).Select(i => bus.ReadDoubleWord(at + (ulong)(4 * i))).ToArray();
                var bytes = bus.ReadBytes(d[0], (int)(d[2] & 0xFFFFFF));
                if((d[3] & 0xF) != 1)
                {
                    regs.NotModelled($"crypto engine {d[3] & 0xF}");
                }
                else if((d[3] & 0x10) != 0)                     // settings of the engine: 0 mode, 8 key
                {
                    var which = d[3] >> 8 & 0xFF;
                    if(which == 0)
                    {
                        mode = BitConverter.ToUInt32(bytes, 0);
                    }
                    else if(which == 8)
                    {
                        key = bytes;
                    }
                }
                else if(key != null)
                {
                    if((mode >> 8 & 0x1FF) != 1)
                    {
                        regs.NotModelled("an AES mode other than ECB");
                    }
                    for(var i = 0; i + 16 <= bytes.Length; i += 16)
                    {
                        o.AddRange(NrfAes.Block(key, bytes.Skip(i).Take(16).ToArray()));
                    }
                }
                at = d[1];
            }
            for(var at = regs.Reg("CRYPTMSTRDMA.PUSHADDRLSB").Value; at > 1 && o.Count > 0;)
            {
                var to = bus.ReadDoubleWord(at);
                var n = Math.Min(o.Count, (int)(bus.ReadDoubleWord(at + 8) & 0xFFFFFF));
                bus.WriteBytes(o.Take(n).ToArray(), to);
                o.RemoveRange(0, n);
                at = bus.ReadDoubleWord(at + 4);
            }
            regs.Reg("CRYPTMSTRDMA.INTSTATRAW").Value |= 0x12;
        }

        private const uint Depth = 16;
        private ulong since = ulong.MaxValue, taken;
        private readonly Random random;         // not random: the same in every run, another one in each chip
        private static int made;
    }
}

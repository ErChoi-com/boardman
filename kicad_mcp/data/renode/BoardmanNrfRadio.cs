//
// The radio of Nordic's nRF chips with what belongs to it: the air between chips (BoardmanAir), packet encryption (CCM) and private addresses (AAR).
// Registers come as data (BoardmanNrf.cs); delays and sensitivities are the recipe's, each with its source there.
//
// On the air are bits: access address, whitened header, payload and CRC, as the chip would send them, each packet with its own start time. A receiver takes
// a packet only if it listened, on that frequency and mode, before the packet began, and one of its addresses fits. CRC and whitening
// are worked out by each side from its own registers, so a wrong setting shows as it does on a board: a bad CRC, or silence.
// Two packets that overlap on one frequency spoil each other, unless one is much stronger.
//
// Not modelled: 802.15.4 (energy detection, clear channel), antenna direction (AoA, AoD), frequency error. Loss, distance and interference can be set; they're never a result.
//
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;

using Antmicro.Renode.Core;
using Antmicro.Renode.Core.Structure;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Time;
using Antmicro.Renode.Utilities;
using Newtonsoft.Json.Linq;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public sealed class AirPacket
    {
        public ulong Start;                     // the first bit of the preamble, ps since the emulation began
        public double Mhz, Dbm;
        public string Mode;
        public int AddressBits;
        public bool[] Bits;                     // from the address on, before coding; null until the sender has read its memory
        public ulong Cut = ulong.MaxValue;      // the sender stopped here
        public BoardmanNrfRadio Sender;
        public int Preamble = 8;

        public ulong Bit => Mode.EndsWith("2m") ? 500000UL : 1000000UL;
        public bool Coded => Mode.StartsWith("ble_lr");

        // when bit n (counted from the address) begins
        public ulong TimeOf(int n)
        {
            if(!Coded)
            {
                return Start + (ulong)(Preamble + n) * Bit;
            }
            // preamble 80 us; address at 8 us a bit, CI 16, TERM1 24; then 8 or 2 us a bit
            return n <= AddressBits ? Start + (ulong)(80 + 8 * n) * NrfChip.Us
                : Start + (ulong)(80 + 8 * AddressBits + 40 + (Mode == "ble_lr125k" ? 8 : 2) * (n - AddressBits)) * NrfChip.Us;
        }

        public ulong End => Bits == null ? TimeOf(AddressBits) : Math.Min(Cut, TimeOf(Bits.Length) + (Coded ? (Mode == "ble_lr125k" ? 24UL : 6UL) * NrfChip.Us : 0));
    }

    public static class BoardmanAirExtensions
    {
        public static void CreateBoardmanAir(this Emulation emulation, string name)
        {
            emulation.ExternalsManager.AddExternal(new BoardmanAir(), name);
        }
    }

    public class BoardmanAir : IExternal, IConnectable<BoardmanNrfRadio>
    {
        public void AttachTo(BoardmanNrfRadio radio)
        {
            lock(sync)
            {
                radios.Add(radio);
                radio.Join(this, EmulationManager.Instance.CurrentEmulation.MasterTimeSource.ElapsedVirtualTime.Ticks * 1000
                    - radio.Chip.Machine.ClockSource.CurrentValue.Ticks * 1000);     // a machine's clock starts when it is made
                foreach(var p in packets.Where(p => p.Sender == null))
                {
                    radio.Hear(p);
                }
            }
        }

        public void DetachFrom(BoardmanNrfRadio radio)
        {
            lock(sync)
            {
                radios.Remove(radio);
                radio.Join(null, 0);
            }
        }

        // Delivery takes the other machine's locks, so it is done with ours free.
        public void Send(AirPacket p)
        {
            BoardmanNrfRadio[] to;
            lock(sync)
            {
                packets.Add(p);
                if(p.Sender != null)
                {
                    log.Add(p);
                    if(packets.Count > 200)
                    {
                        packets.RemoveAll(q => q.Sender != null && q.Bits != null && q.End + 20000 * NrfChip.Us < p.Start);
                    }
                }
                to = radios.Where(r => r != p.Sender && !Lost(p, r)).ToArray();
            }
            foreach(var r in to)
            {
                if(p.Sender == null)
                {
                    r.Chip.Machine.LocalTimeSource.ExecuteInNearestSyncedState(_ => r.Hear(p));
                }
                else
                {
                    r.Chip.Machine.HandleTimeDomainEvent(r.Hear, p, TimeDomainsManager.Instance.GetEffectiveVirtualTimeStamp());
                }
            }
        }

        // the sender has read its packet out of memory: a partner that answers it can be planned
        public void Filled(AirPacket p)
        {
            Step[] next;
            lock(sync)
            {
                var n = log.IndexOf(p);
                next = script.Where(s => s.AfterHeard == n).ToArray();
                script.RemoveAll(s => s.AfterHeard == n);
            }
            foreach(var s in next)
            {
                s.Packet.Start = p.End + (ulong)(s.Us * NrfChip.Us);
                Send(s.Packet);
            }
        }

        public List<AirPacket> Over(AirPacket p, double within)
        {
            lock(sync)
            {
                return packets.Where(q => q != p && Math.Abs(q.Mhz - p.Mhz) < within && q.Start < p.End && q.End > p.Start).ToList();
            }
        }

        public AirPacket OnAir(ulong at, double mhz, BoardmanNrfRadio except)
        {
            lock(sync)
            {
                return packets.Where(q => q.Sender != except && q.Mhz == mhz && q.Start <= at && at < q.End).OrderByDescending(q => q.Dbm).FirstOrDefault();
            }
        }

        // power at the receiver
        public double Level(AirPacket p, BoardmanNrfRadio at)
        {
            return p.Sender == null ? p.Dbm : p.Dbm - (between.TryGetValue((p.Sender, at), out var db) ? db : PathLossDb);
        }

        public void SetPathLoss(BoardmanNrfRadio a, BoardmanNrfRadio b, double db)
        {
            between[(a, b)] = between[(b, a)] = db;
        }

        public double PathLossDb { get; set; } = 50;
        public double LossPercent { get; set; }         // of the packets, chosen by LossSeed: an input, never a result
        public int LossSeed { get; set; } = 1;

        private bool Lost(AirPacket p, BoardmanNrfRadio at)
        {
            if(LossPercent <= 0)
            {
                return false;
            }
            var x = p.Start / 1000 * 2862933555777941757UL + (ulong)(radios.IndexOf(at) * 104729 + LossSeed) * 3202034522624059733UL;
            x ^= x >> 31;
            x *= 0x9E3779B97F4A7C15UL;
            x ^= x >> 29;
            return x % 100000 < (ulong)(LossPercent * 1000);
        }

        // ------------------------------------------------------------------ a partner for tests: sends what a file says, and lists what it heard
        public void Play(string file)
        {
            foreach(var e in (JArray)JObject.Parse(File.ReadAllText(file))["send"] ?? new JArray())
            {
                var bytes = Misc.HexStringToByteArray((string)e["bytes"]);
                var p = new AirPacket
                {
                    Mhz = (double)e["mhz"],
                    Mode = (string)e["mode"],
                    Dbm = e["dbm"] != null ? (double)e["dbm"] : -50,
                    Bits = bytes.SelectMany(b => Enumerable.Range(0, 8).Select(i => (b >> i & 1) != 0)).ToArray(),
                    AddressBits = 32,
                    Preamble = (string)e["mode"] == "ble_2m" ? 16 : 8
                };
                if(e["at_us"] != null)
                {
                    p.Start = (ulong)((double)e["at_us"] * NrfChip.Us);
                    Send(p);
                }
                else
                {
                    script.Add(new Step { Packet = p, AfterHeard = (int)e["after"]["heard"], Us = (double)e["after"]["us"] });
                }
            }
        }

        // every packet the chips sent: start and end in ns, MHz, mode, dBm, bits on air, bytes
        public string Heard()
        {
            lock(sync)
            {
                return "[" + string.Join(",\n", log.Where(p => p.Bits != null).Select(p =>
                {
                    var sent = p.Cut == ulong.MaxValue ? p.Bits.Length : Enumerable.Range(0, p.Bits.Length + 1).Last(n => n == 0 || p.TimeOf(n) <= p.Cut);
                    return string.Format(CultureInfo.InvariantCulture, "{{\"start_ns\":{0},\"end_ns\":{1},\"mhz\":{2},\"mode\":\"{3}\",\"dbm\":{4},\"bits\":{5},\"bytes\":\"{6}\",\"from\":{7}}}",
                        p.Start / 1000, p.End / 1000, p.Mhz, p.Mode, p.Dbm, sent, NrfBits.Hex(p.Bits), radios.IndexOf(p.Sender));
                })) + "]";
            }
        }

        public void WriteHeard(string file) => File.WriteAllText(file, Heard());

        public int PacketsSent => log.Count;

        private sealed class Step
        {
            public AirPacket Packet;
            public int AfterHeard;
            public double Us;
        }

        private readonly object sync = new object();
        private readonly List<BoardmanNrfRadio> radios = new List<BoardmanNrfRadio>();
        private readonly List<AirPacket> packets = new List<AirPacket>();
        private readonly List<AirPacket> log = new List<AirPacket>();
        private readonly List<Step> script = new List<Step>();
        private readonly Dictionary<(BoardmanNrfRadio, BoardmanNrfRadio), double> between = new Dictionary<(BoardmanNrfRadio, BoardmanNrfRadio), double>();
    }

    public static class NrfBits
    {
        public static void Add(List<bool> to, uint value, int bits, bool msbFirst)
        {
            for(var i = 0; i < bits; i++)
            {
                to.Add((value >> (msbFirst ? bits - 1 - i : i) & 1) != 0);
            }
        }

        public static uint Take(Func<int, bool> bit, int from, int bits, bool msbFirst)
        {
            uint v = 0;
            for(var i = 0; i < bits; i++)
            {
                if(bit(from + i))
                {
                    v |= 1u << (msbFirst ? bits - 1 - i : i);
                }
            }
            return v;
        }

        public static string Hex(bool[] bits)
        {
            var s = new StringBuilder();
            for(var i = 0; i < bits.Length; i += 8)
            {
                var b = 0;
                for(var j = 0; j < 8 && i + j < bits.Length; j++)
                {
                    b |= bits[i + j] ? 1 << j : 0;
                }
                s.Append(b.ToString("x2"));
            }
            return s.ToString();
        }

        // x^7 + x^4 + 1; the register's bit 0 is the last position
        public static bool[] Whitening(uint start, int n)
        {
            var w = new bool[n];
            var v = start & 0x7F;
            for(var i = 0; i < n; i++)
            {
                w[i] = (v & 1) != 0;
                v >>= 1;
                if(w[i])
                {
                    v ^= 0x44;
                }
            }
            return w;
        }

        public static uint Crc(IEnumerable<bool> bits, int width, uint poly, uint init)
        {
            if(width == 0)
            {
                return 0;
            }
            var mask = width == 32 ? 0xFFFFFFFF : (1u << width) - 1;
            var crc = init & mask;
            foreach(var b in bits)
            {
                var back = ((crc >> (width - 1) & 1) != 0) ^ b;
                crc = (crc << 1) & mask;
                if(back)
                {
                    crc ^= (poly | 1) & mask;
                }
            }
            return crc;
        }
    }

    public class BoardmanNrfRadio : NrfBlock
    {
        public BoardmanNrfRadio(IMachine machine, string data, string block = "RADIO") : base(machine, data, block)
        {
            this.machine = machine;
            radioOf[chip] = this;
            regs.On("TXEN", () => Enable(true));
            regs.On("RXEN", () => Enable(false));
            regs.On("START", Start);
            regs.On("STOP", Stop, 1);
            regs.On("DISABLE", Disable, 2);
            regs.On("RSSISTART", () => regs.After(NrfChip.Us / 4, () =>
            {
                var p = air?.OnAir(chip.Now + offset, Mhz, this);
                var dbm = p == null ? -100 : air.Level(p, this);
                regs.Reg("RSSISAMPLE").Value = (uint)Math.Max(0, Math.Min(127, Math.Round(-dbm)));
                regs.Event("RSSIEND");
            }));
            regs.On("RSSISTOP", () => { });
            regs.On("BCSTART", () =>
            {
                counted = chip.Now;
                counting = true;
                PlanCount();
            });
            regs.On("BCSTOP", () => counting = false, 1);
            regs.Reg("BCC").OnWrite = (_, __) => PlanCount();
            regs.Reg("POWER").OnWrite = (old, v) =>
            {
                if((v & 1) == 0)
                {
                    Reset();
                    regs.Reg("POWER").Value = 0;
                }
            };
            regs.Reg("STATE").OnRead = () => (uint)state;
            foreach(var r in new[] { "DFEMODE", "CTEINLINECONF" })
            {
                regs.Reg(r).OnWrite = (_, v) =>
                {
                    if((v & 3) != 0)
                    {
                        regs.NotModelled("direction finding");
                    }
                };
            }
            white = regs.Has("DATAWHITEIV") ? regs.Reg("DATAWHITEIV") : regs.Reg("DATAWHITE");
            white.OnWrite = (_, v) => white.Value = v | 0x40;
            pcnf0 = new[] { "LFLEN", "S0LEN", "S1LEN", "S1INCL" }.ToDictionary(f => f, f => regs.Field("PCNF0", f));
            pcnf1 = new[] { "MAXLEN", "STATLEN", "BALEN", "ENDIAN", "WHITEEN" }.ToDictionary(f => f, f => regs.Field("PCNF1", f));
        }

        public override void Reset()
        {
            base.Reset();
            CutShort();
            state = State.Disabled;
            going++;
            receiving = null;
            counting = false;
        }

        public void Join(BoardmanAir air, ulong offset)
        {
            this.air = air;
            this.offset = offset;
        }

        // ------------------------------------------------------------------ ramp-up and states
        private void Enable(bool tx)
        {
            if(state != State.Disabled && !(state == State.TxIdle && !tx) && !(state == State.RxIdle && tx))
            {
                Wrong(tx ? "TXEN" : "RXEN");
                return;
            }
            if(!chip.Crystal && !toldCrystal)
            {
                toldCrystal = true;
                this.Log(LogLevel.Error, "RADIO is switched on without the 32 MHz crystal (TASKS_HFCLKSTART, then wait for HFCLKSTARTED): a real chip sends off frequency or not at all");
            }
            going++;
            transmit = tx;
            mode = Mode();
            var fast = regs.Field("MODECNF0", "RU").On || regs.Field("TIMING", "RU").On;
            var shorts = regs.Reg("SHORTS").Value;
            var tifs = regs.Field("TIFS", "TIFS").Value;
            var byShortcut = lastDisabled == chip.Now && (shorts >> (tx ? 2 : 3) & 1) != 0 && (shorts >> 1 & 1) != 0;
            var gap = !fast && tifs != 0 && (shorts & (1 << 2 | 1 << 3)) != 0;             // the hardware keeps the gap on the air; the first ramp-up takes another time then
            var ramp = gap && !byShortcut ? Delay(tx ? "tx_ramp_gap" : "rx_ramp_gap") : Delay(tx ? "tx_ramp" : "rx_ramp", fast ? "fast" : "default");
            var ready = chip.Now + ramp;
            if(gap && byShortcut)
            {
                // the receiver opens a little early
                var first = lastBit + tifs * NrfChip.Us;
                ready = Math.Max(ready, tx ? first - (ulong)Signed("tx_start") : first - Delay("rx_early"));
            }
            state = tx ? State.TxRampUp : State.RxRampUp;
            var mine = going;
            regs.At(ready, () =>
            {
                if(mine != going)
                {
                    return;
                }
                state = tx ? State.TxIdle : State.RxIdle;
                Tell(tx ? "TXREADY" : "RXREADY");
                Tell("READY");
            });
        }

        private void Start()
        {
            if(state == State.TxIdle)
            {
                Transmit();
            }
            else if(state == State.RxIdle)
            {
                state = State.Rx;
                listening = chip.Now;
                pointer = regs.Reg("PACKETPTR").Value;
            }
            else
            {
                Wrong("START");
            }
        }

        private void Stop()
        {
            if(state == State.Tx || state == State.Rx)
            {
                going++;
                CutShort();
                receiving = null;
                counting = false;
                state = state == State.Tx ? State.TxIdle : State.RxIdle;
            }
        }

        private void Disable()
        {
            var wasTx = state == State.Tx || state == State.TxIdle || state == State.TxRampUp;
            if(state == State.Disabled)
            {
                lastDisabled = chip.Now;
                regs.Event("DISABLED");
                return;
            }
            if(state == State.TxDisable || state == State.RxDisable)
            {
                return;
            }
            going++;
            CutShort();
            receiving = null;
            counting = false;
            state = wasTx ? State.TxDisable : State.RxDisable;
            var mine = going;
            Action off = () =>
            {
                if(mine == going)
                {
                    state = State.Disabled;
                    lastDisabled = chip.Now;
                    regs.Event("DISABLED");
                }
            };
            regs.After(Delay(wasTx ? "tx_disable" : "rx_disable"), off);
        }

        private void Wrong(string task)
        {
            this.Log(LogLevel.Warning, "RADIO: task {0} in state {1}, which the manual doesn't allow; ignored", task, state);
        }

        // ------------------------------------------------------------------ sending
        private void Transmit()
        {
            state = State.Tx;
            going++;
            var mine = going;
            pointer = regs.Reg("PACKETPTR").Value;
            var head = new List<bool>();
            Address(regs.Reg("TXADDRESS").Value & 7, head);
            var p = new AirPacket
            {
                Start = (ulong)((long)(chip.Now + offset) + Signed("tx_start")),
                Mhz = Mhz,
                Mode = mode,
                Dbm = Power,
                AddressBits = head.Count,
                Sender = this,
                Preamble = Preamble
            };
            sending = p;
            air?.Send(p);
            regs.After(2 * NrfChip.Us, () =>
            {
                if(mine != going)
                {
                    return;
                }
                int payloadEnd;
                p.Bits = Frame(head, out payloadEnd);
                air?.Filled(p);
                var late = Delay("tx_end");
                regs.At(p.TimeOf(p.AddressBits) - (p.Coded ? 40 * NrfChip.Us : 0) - offset + late, () =>
                {
                    if(mine == going)
                    {
                        Tell("ADDRESS");
                        Tell("FRAMESTART");
                    }
                });
                regs.At(p.TimeOf(payloadEnd) - offset + late, () =>
                {
                    if(mine == going)
                    {
                        Tell("PAYLOAD");
                    }
                });
                var end = p.TimeOf(p.Bits.Length) - offset + late;
                regs.At(end, () =>
                {
                    if(mine == going)
                    {
                        lastBit = p.End - offset;
                        counting = false;
                        sending = null;
                        state = State.TxIdle;
                        Tell("END");
                        if(!p.Coded)
                        {
                            Tell("PHYEND");
                        }
                    }
                });
                if(p.Coded)
                {
                    regs.At(p.End - offset + late, () =>
                    {
                        if(mine == going)
                        {
                            Tell("PHYEND");
                        }
                    });
                }
            });
        }

        private void CutShort()
        {
            if(sending != null)
            {
                sending.Cut = chip.Now + offset;
                if(sending.Bits == null)
                {
                    sending.Bits = new bool[0];
                }
                sending = null;
            }
        }

        private void Address(uint logical, List<bool> to)
        {
            var n = (int)pcnf1["BALEN"].Value;
            var b = regs.Reg(logical == 0 ? "BASE0" : "BASE1").Value;
            var prefix = regs.Reg(logical < 4 ? "PREFIX0" : "PREFIX1").Value >> (int)(logical % 4 * 8) & 0xFF;
            for(var i = 4 - n; i < 4; i++)
            {
                NrfBits.Add(to, b >> (8 * i) & 0xFF, 8, false);
            }
            NrfBits.Add(to, prefix, 8, false);
        }

        private bool[] Frame(List<bool> head, out int payloadEnd)
        {
            var bus = machine.SystemBus;
            var msb = pcnf1["ENDIAN"].On;
            var at = (ulong)pointer;
            var bits = new List<bool>(head);
            uint length = 0;
            if(pcnf0["S0LEN"].On)
            {
                NrfBits.Add(bits, bus.ReadByte(at++), 8, msb);
            }
            if(pcnf0["LFLEN"].On)
            {
                length = bus.ReadByte(at++) & ((1u << (int)pcnf0["LFLEN"].Value) - 1);
                NrfBits.Add(bits, length, (int)pcnf0["LFLEN"].Value, msb);
            }
            if(pcnf0["S1LEN"].On || pcnf0["S1INCL"].On)
            {
                var s1 = bus.ReadByte(at++);
                NrfBits.Add(bits, s1, (int)pcnf0["S1LEN"].Value, msb);
            }
            var n = (int)Math.Min(length + pcnf1["STATLEN"].Value, pcnf1["MAXLEN"].Value);
            foreach(var b in n > 0 ? bus.ReadBytes(at, n) : new byte[0])
            {
                NrfBits.Add(bits, b, 8, msb);
            }
            payloadEnd = bits.Count;
            NrfBits.Add(bits, CrcOf(bits, head.Count), CrcBits, true);
            if(pcnf1["WHITEEN"].On)
            {
                var w = NrfBits.Whitening(white.Value & 0x7F, bits.Count - head.Count);
                for(var i = 0; i < w.Length; i++)
                {
                    bits[head.Count + i] ^= w[i];
                }
            }
            return bits.ToArray();
        }

        private int CrcBits => (int)regs.Field("CRCCNF", "LEN").Value * 8;

        private uint CrcOf(IEnumerable<bool> bits, int address)
        {
            return NrfBits.Crc(bits.Skip(regs.Field("CRCCNF", "SKIPADDR").Value == 0 ? 0 : address), CrcBits, regs.Reg("CRCPOLY").Value, regs.Reg("CRCINIT").Value);
        }

        // ------------------------------------------------------------------ receiving
        // the air says that a packet has begun, or will; decided when its address has passed
        public void Hear(AirPacket p)
        {
            var decide = p.TimeOf(p.AddressBits) - (p.Coded ? 40 * NrfChip.Us : 0) + Delay("rx_address", p.Mode);
            if(decide < chip.Now + offset)
            {
                if(!toldStep)
                {
                    toldStep = true;
                    this.Log(LogLevel.Error, "The time step between the chips is too long for their radio link: a packet arrived {0} us late. Use `emulation SetGlobalQuantum \"0.00001\"`",
                        (chip.Now + offset - decide) / NrfChip.Us);
                }
                return;
            }
            chip.At(decide - offset, () => Begin(p));
        }

        private void Begin(AirPacket p)
        {
            if(state != State.Rx || receiving != null || p.Mhz != Mhz || !SameMode(p.Mode) || p.TimeOf(0) < listening + offset + Delay("rx_preamble")
                || air == null || air.Level(p, this) < Limit(p.Mode) || (p.Cut != ulong.MaxValue && p.Cut < p.TimeOf(p.AddressBits)))
            {
                return;
            }
            var n = (int)pcnf1["BALEN"].Value * 8 + 8;
            var address = p.Sender != null && p.Bits == null ? null : p.Bits;
            if(address == null || address.Length < n)
            {
                return;
            }
            var match = -1;
            for(uint a = 0; a < 8 && match < 0; a++)
            {
                if((regs.Reg("RXADDRESSES").Value >> (int)a & 1) != 0)
                {
                    var mine = new List<bool>();
                    Address(a, mine);
                    if(mine.SequenceEqual(address.Take(n)))
                    {
                        match = (int)a;
                    }
                }
            }
            if(match < 0)
            {
                return;
            }
            receiving = new Reception { Packet = p, Address = n, Late = Delay("rx_end", p.Mode) };
            if(pcnf1["WHITEEN"].On)
            {
                receiving.White = NrfBits.Whitening(white.Value & 0x7F, 2200);
            }
            going++;
            regs.Reg("RXMATCH").Value = (uint)match;
            Tell("ADDRESS");
            Tell("FRAMESTART");
            var r = receiving;
            if(r == null)
            {
                return;
            }
            // the header, then what depends on the length in it
            var lf = (int)pcnf0["LFLEN"].Value;
            var s0 = pcnf0["S0LEN"].On ? 8 : 0;
            r.Header = s0 + lf + (int)pcnf0["S1LEN"].Value;
            During(r, r.Header, () =>
            {
                var msb = pcnf1["ENDIAN"].On;
                var length = NrfBits.Take(i => r.Bit(i), s0, lf, msb);
                var all = (int)(length + pcnf1["STATLEN"].Value);
                r.Payload = Math.Min(all, (int)pcnf1["MAXLEN"].Value);
                r.CutOff = all > r.Payload;
                if(regs.Field("DACNF", "ENA0").Width < 32 && (regs.Reg("DACNF").Value & 0xFF) != 0)
                {
                    During(r, r.Header + 48, () => MatchDevice(r, s0));
                }
                During(r, r.Header + 8 * r.Payload, () =>
                {
                    Store(r, r.Payload);
                    Tell("PAYLOAD");
                });
                During(r, r.Header + 8 * r.Payload + CrcBits, () => Finish(r));
            });
        }

        private void During(Reception r, int bit, Action then)
        {
            var mine = going;
            regs.At(r.Packet.TimeOf(r.Address + bit) - offset + r.Late, () =>
            {
                if(mine == going && receiving == r)
                {
                    then();
                }
            });
        }

        private void MatchDevice(Reception r, int s0)
        {
            var low = NrfBits.Take(i => r.Bit(i), r.Header, 32, false);
            var high = NrfBits.Take(i => r.Bit(i), r.Header + 32, 16, false);
            var random = s0 > 0 && r.Bit(6) ? 1u : 0;
            for(var i = 0; i < 8; i++)
            {
                if(regs.Field("DACNF", $"ENA{i}").On && regs.Reg($"DAB{i}").Value == low && (regs.Reg($"DAP{i}").Value & 0xFFFF) == high
                    && regs.Field("DACNF", $"TXADD{i}").Value == random)
                {
                    regs.Reg("DAI").Value = (uint)i;
                    Tell("DEVMATCH");
                    return;
                }
            }
            Tell("DEVMISS");
        }

        // what has come in so far goes to memory
        private void Store(Reception r, int payload)
        {
            var msb = pcnf1["ENDIAN"].On;
            var bytes = new List<byte>();
            var at = 0;
            if(pcnf0["S0LEN"].On)
            {
                bytes.Add((byte)NrfBits.Take(i => r.Bit(i), at, 8, msb));
                at += 8;
            }
            if(pcnf0["LFLEN"].On)
            {
                bytes.Add((byte)NrfBits.Take(i => r.Bit(i), at, (int)pcnf0["LFLEN"].Value, msb));
                at += (int)pcnf0["LFLEN"].Value;
            }
            if(pcnf0["S1LEN"].On || pcnf0["S1INCL"].On)
            {
                bytes.Add((byte)NrfBits.Take(i => r.Bit(i), at, (int)pcnf0["S1LEN"].Value, msb));
                at += (int)pcnf0["S1LEN"].Value;
            }
            for(var i = 0; i < payload; i++)
            {
                bytes.Add((byte)NrfBits.Take(j => r.Bit(j), at + 8 * i, 8, msb));
            }
            machine.SystemBus.WriteBytes(bytes.ToArray(), pointer);
        }

        private void Finish(Reception r)
        {
            var end = r.Header + 8 * r.Payload;
            var other = air.Over(r.Packet, 1).Where(o => o.Sender != this && air.Level(o, this) > air.Level(r.Packet, this) - 10).ToList();
            foreach(var o in other)
            {
                r.Spoil(o);
            }
            if(other.Count > 0)
            {
                Store(r, r.Payload);
            }
            var got = NrfBits.Take(i => r.Bit(i), end, CrcBits, true);
            var bits = Enumerable.Range(0, r.Address).Select(i => r.Packet.Bits[i]).Concat(Enumerable.Range(0, end).Select(r.Bit));
            var good = CrcBits == 0 || got == CrcOf(bits, r.Address);
            if(CrcBits != 0)
            {
                regs.Reg("RXCRC").Value = got;
                regs.Reg("CRCSTATUS").Value = good ? 1u : 0;
            }
            regs.Reg("PDUSTAT").Value = (r.CutOff ? 1u : 0) | (r.Packet.Mode == "ble_lr500k" ? 2u : 0);
            LastGood = good;
            lastBit = r.Packet.TimeOf(r.Address + end + CrcBits) + (r.Packet.Coded ? (r.Packet.Mode == "ble_lr125k" ? 24UL : 6UL) * NrfChip.Us : 0) - offset;
            receiving = null;
            counting = false;
            state = State.RxIdle;
            PacketDone?.Invoke();
            if(CrcBits != 0)
            {
                Tell(good ? "CRCOK" : "CRCERROR");
            }
            Tell("END");
            Tell("PHYEND");
        }

        private sealed class Reception
        {
            public AirPacket Packet;
            public int Address, Header, Payload;
            public bool CutOff;
            public ulong Late;
            public bool[] White;
            private readonly HashSet<int> spoilt = new HashSet<int>();

            // bit i after the address, whitening taken off; noise where nothing was sent
            public bool Bit(int i)
            {
                var n = Address + i;
                var sent = n < Packet.Bits.Length && (Packet.Cut == ulong.MaxValue || Packet.TimeOf(n + 1) <= Packet.Cut) ? Packet.Bits[n] : (n * 7 % 5 & 1) != 0;
                return sent ^ (White != null && White[i]) ^ spoilt.Contains(i);
            }

            public void Spoil(AirPacket o)
            {
                for(var i = 0; i < Packet.Bits.Length - Address; i++)
                {
                    var t = Packet.TimeOf(Address + i);
                    if(t >= o.Start && t < o.End && i % 3 != 1)
                    {
                        spoilt.Add(i);
                    }
                }
            }
        }

        // ------------------------------------------------------------------ the bit counter
        private void PlanCount()
        {
            var bcc = regs.Reg("BCC").Value;
            var serial = ++counts;
            if(!counting || bcc == 0)
            {
                return;
            }
            var bit = (mode ?? "ble_1m").EndsWith("2m") ? 500000UL : mode == "ble_lr125k" ? 8 * NrfChip.Us : mode == "ble_lr500k" ? 2 * NrfChip.Us : NrfChip.Us;
            var at = counted + bcc * bit;
            if(at < chip.Now)
            {
                return;
            }
            regs.At(at, () =>
            {
                if(counting && serial == counts)
                {
                    if(receiving != null)
                    {
                        Store(receiving, Math.Max(0, ((int)bcc - receiving.Header) / 8));
                    }
                    Tell("BCMATCH");
                }
            });
        }

        // ------------------------------------------------------------------ settings
        private void Tell(string ev)
        {
            if(regs.Events.ContainsKey(ev))
            {
                regs.Event(ev);
            }
        }

        private string Mode()
        {
            var m = regs.Field("MODE", "MODE").Value;
            switch(m)
            {
                case 0: return "nrf_1m";
                case 1: return "nrf_2m";
                case 3: return "ble_1m";
                case 4: return "ble_2m";
                case 5: return "ble_lr125k";
                case 6: return "ble_lr500k";
                default:
                    regs.NotModelled(m == 15 ? "802.15.4" : $"radio mode {m}");
                    return "none";
            }
        }

        private bool SameMode(string other) => mode == other || (mode.StartsWith("ble_lr") && other.StartsWith("ble_lr"));

        private int Preamble => mode == "ble_2m" ? 16 : 8;

        private double Mhz => (regs.Field("FREQUENCY", "MAP").On ? 2360 : 2400) + regs.Field("FREQUENCY", "FREQUENCY").Value;

        private double Power
        {
            get
            {
                var v = regs.Reg("TXPOWER").Value;
                return regs.Options["tx_dbm"]?[v.ToString()] is JToken t ? (double)t : (sbyte)(byte)v;
            }
        }

        private double Signed(string what, string key = null)
        {
            var t = regs.Options["delays_us"]?[what];
            if(t is JObject o)
            {
                t = o[key ?? mode] ?? o["*"];
            }
            return t == null ? throw new RecoverableException($"RADIO: the recipe gives no delay {what} for {key ?? mode}") : (double)t * NrfChip.Us;
        }

        private ulong Delay(string what, string key = null) => (ulong)Math.Max(0, Signed(what, key));
        private double Limit(string m) => (double)(regs.Options["sensitivity_dbm"]?[m] ?? -90);

        // CCM works on a packet while it comes in: is one on its way to this address, and when it's done
        public bool Fills(uint at) => receiving != null && pointer == at;
        public Action PacketDone;
        public bool LastGood { get; private set; }
        public static BoardmanNrfRadio Of(NrfChip chip) => radioOf.TryGetValue(chip, out var r) ? r : null;
        public NrfChip Chip => chip;

        private BoardmanAir air;
        private ulong offset, listening, lastBit, lastDisabled = ulong.MaxValue, counted;
        private uint pointer;
        private int going, counts;
        private bool transmit, counting, toldCrystal, toldStep;
        private string mode;
        private State state;
        private AirPacket sending;
        private Reception receiving;
        private readonly Dictionary<string, NrfField> pcnf0, pcnf1;
        private readonly NrfReg white;
        private readonly IMachine machine;
        private static readonly System.Collections.Concurrent.ConcurrentDictionary<NrfChip, BoardmanNrfRadio> radioOf = new System.Collections.Concurrent.ConcurrentDictionary<NrfChip, BoardmanNrfRadio>();

        private enum State
        {
            Disabled = 0, RxRampUp = 1, RxIdle = 2, Rx = 3, RxDisable = 4, TxRampUp = 9, TxIdle = 10, Tx = 11, TxDisable = 12
        }
    }

    // ------------------------------------------------------------------------------------------------ packet encryption and private addresses, one address
    public class BoardmanNrfCcmAar : NrfShared
    {
        public BoardmanNrfCcmAar(IMachine machine, string data) : this(machine, data, new NrfCcm(machine, data), new NrfAar(machine, data))
        {
        }

        private BoardmanNrfCcmAar(IMachine machine, string data, NrfCcm ccm, NrfAar aar) : base(machine, data, "CCM", (2, ccm), (3, aar))
        {
            IRQ = new GPIO();
            ccm.Out = aar.Out = () => IRQ.Set(ccm.Line.IsSet || aar.Line.IsSet);
        }

        public GPIO IRQ { get; }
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

    public sealed class NrfCcm : NrfFunction
    {
        public NrfCcm(IMachine machine, string data) : base(machine, data, "CCM")
        {
            regs.On("KSGEN", () =>
            {
                var mine = ++run;
                // the result of a sending job is in memory at once, as the radio may read it while the key stream still runs on a real chip
                var both = (regs.Reg("SHORTS").Value & 1) != 0;
                if(both && !Decrypts)
                {
                    Encrypt();
                }
                regs.After(regs.OptionPs("keystream_us", 50), () =>
                {
                    if(mine == run)
                    {
                        already = both && !Decrypts;
                        regs.Event("ENDKSGEN");
                        already = false;
                    }
                });
            });
            regs.On("CRYPT", Crypt);
            regs.On("STOP", () => run++, 1);
            regs.On("RATEOVERRIDE", () => { });
        }

        public override void Enable(bool on)
        {
            run++;
        }

        private bool Decrypts => regs.Field("MODE", "MODE").Value == 1;

        private void Crypt()
        {
            var mine = ++run;
            Action done = () =>
            {
                if(mine == run)
                {
                    regs.Event("ENDCRYPT");
                }
            };
            if(!Decrypts)
            {
                if(!already)
                {
                    Encrypt();
                }
                regs.After(PacketTime(machine.SystemBus.ReadByte(regs.Reg("INPTR").Value + 1u) + 4u), done);
                return;
            }
            var radio = BoardmanNrfRadio.Of(chip);
            if(radio != null && radio.Fills(regs.Reg("INPTR").Value))
            {
                radio.PacketDone = () =>
                {
                    radio.PacketDone = null;
                    if(mine == run)
                    {
                        Decrypt();
                        regs.Event("ENDCRYPT");
                    }
                };
                return;
            }
            regs.After(PacketTime(machine.SystemBus.ReadByte(regs.Reg("INPTR").Value + 1u)), () =>
            {
                if(mine == run)
                {
                    Decrypt();
                    done();
                }
            });
        }

        // no longer than the packet takes on the air at the chosen rate
        private ulong PacketTime(uint bytes)
        {
            var rate = regs.Field("MODE", "DATARATE").Value;
            return (ulong)((bytes + 2) * 8 * (rate == 1 ? 0.5 : rate == 2 ? 8 : rate == 3 ? 2 : 1) * NrfChip.Us);
        }

        private int Most => regs.Field("MODE", "LENGTH").On ? (int)regs.Reg("MAXPACKETSIZE").Value : 27;

        private (byte[] Key, byte[] Nonce) Job()
        {
            var c = machine.SystemBus.ReadBytes(regs.Reg("CNFPTR").Value, 33);
            var nonce = new byte[13];
            Array.Copy(c, 16, nonce, 0, 5);
            nonce[4] = (byte)((nonce[4] & 0x7F) | (c[24] & 1) << 7);
            Array.Copy(c, 25, nonce, 5, 8);
            return (c.Take(16).ToArray(), nonce);
        }

        private byte Header(byte b) => (byte)(b & (regs.Has("HEADERMASK") ? regs.Reg("HEADERMASK").Value : 0xE3));

        private void Encrypt()
        {
            var bus = machine.SystemBus;
            ulong from = regs.Reg("INPTR").Value, to = regs.Reg("OUTPTR").Value;
            var head = bus.ReadBytes(from, 3);
            var n = Math.Min((int)head[1], Most);
            if(n == 0)
            {
                bus.WriteBytes(head, to);
                return;
            }
            var (key, nonce) = Job();
            var plain = bus.ReadBytes(from + 3, n);
            var mic = Mic(key, nonce, Header(head[0]), plain);
            var body = CounterMode(key, nonce, plain);
            bus.WriteBytes(new[] { head[0], (byte)(n + 4), head[2] }.Concat(body).Concat(mic).ToArray(), to);
        }

        private void Decrypt()
        {
            var bus = machine.SystemBus;
            ulong from = regs.Reg("INPTR").Value, to = regs.Reg("OUTPTR").Value;
            var head = bus.ReadBytes(from, 3);
            var status = regs.Reg("MICSTATUS");
            if(head[1] == 0)
            {
                bus.WriteBytes(head, to);
                status.Value = 1;
                return;
            }
            var n = Math.Min(head[1] - 4, Most);
            status.Value = 0;
            if(n <= 0)
            {
                bus.WriteBytes(new byte[] { head[0], 0, head[2] }, to);
                return;
            }
            var (key, nonce) = Job();
            var data = bus.ReadBytes(from + 3, n + 4);
            var plain = CounterMode(key, nonce, data.Take(n).ToArray());
            status.Value = Mic(key, nonce, Header(head[0]), plain).SequenceEqual(data.Skip(n)) ? 1u : 0;
            bus.WriteBytes(new[] { head[0], (byte)n, head[2] }.Concat(plain).ToArray(), to);
        }

        // AES-CCM as the Bluetooth specification has it (Vol 6 Part E): 4 bytes of MIC, a 2-byte length, one byte of header that is only checked
        private static byte[] CounterMode(byte[] key, byte[] nonce, byte[] data)
        {
            var o = new byte[data.Length];
            for(var i = 0; i < data.Length; i += 16)
            {
                var s = NrfAes.Block(key, Counter(1, nonce, i / 16 + 1));
                for(var j = i; j < Math.Min(data.Length, i + 16); j++)
                {
                    o[j] = (byte)(data[j] ^ s[j - i]);
                }
            }
            return o;
        }

        private static byte[] Mic(byte[] key, byte[] nonce, byte header, byte[] plain)
        {
            var x = NrfAes.Block(key, Counter(0x49, nonce, plain.Length));
            x[1] ^= 1;
            x[2] ^= header;
            x = NrfAes.Block(key, x);
            for(var i = 0; i < plain.Length; i += 16)
            {
                for(var j = i; j < Math.Min(i + 16, plain.Length); j++)
                {
                    x[j - i] ^= plain[j];
                }
                x = NrfAes.Block(key, x);
            }
            var s = NrfAes.Block(key, Counter(1, nonce, 0));
            return Enumerable.Range(0, 4).Select(i => (byte)(x[i] ^ s[i])).ToArray();
        }

        private static byte[] Counter(byte flags, byte[] nonce, int n)
        {
            return new[] { flags }.Concat(nonce).Concat(new[] { (byte)(n >> 8), (byte)n }).ToArray();
        }

        private int run;
        private bool already;
    }

    public sealed class NrfAar : NrfFunction
    {
        public NrfAar(IMachine machine, string data) : base(machine, data, "AAR")
        {
            regs.On("START", () =>
            {
                var mine = ++run;
                var bus = machine.SystemBus;
                var a = bus.ReadBytes((ulong)regs.Reg("ADDRPTR").Value + 3, 6);
                var n = (int)regs.Reg("NIRK").Value & 0x1F;
                var hit = -1;
                for(var i = 0; i < n && hit < 0; i++)
                {
                    var key = bus.ReadBytes((ulong)regs.Reg("IRKPTR").Value + (ulong)(16 * i), 16);
                    var c = NrfAes.Block(key, new byte[13].Concat(new[] { a[5], a[4], a[3] }).ToArray());
                    if(c[15] == a[0] && c[14] == a[1] && c[13] == a[2])
                    {
                        hit = i;
                    }
                }
                regs.After((ulong)(1 + 6 * (hit < 0 ? n : hit + 1)) * NrfChip.Us, () =>
                {
                    if(mine != run)
                    {
                        return;
                    }
                    if(hit >= 0)
                    {
                        regs.Reg("STATUS").Value = (uint)hit;
                    }
                    regs.Event(hit >= 0 ? "RESOLVED" : "NOTRESOLVED");
                    regs.Event("END");
                });
            });
            regs.On("STOP", () =>
            {
                run++;
                regs.Event("END");
            }, 1);
        }

        public override void Enable(bool on)
        {
            run++;
        }

        private int run;
    }
}

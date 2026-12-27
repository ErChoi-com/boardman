//
// ST's GPDMA (STM32H5, U5, H7RS, N6, WBA, U3), written to RM0481 chapter 16 (H5); RM0456 chapter 17 (U5) has the
// same registers. Renode 1.17.1's DMA.STM32WBA55_GPDMA runs a whole block as soon as a channel is enabled, whatever
// request it was told to wait for, so a peripheral's data are copied before they exist (reports/newer_stm32.md).
//
// Each input is a request line, numbered as CxTR2.REQSEL numbers it; each output is a channel's interrupt.
//   - A request moves one programmed burst (BREQ = 1: one block) on the enabled channel that selects it. A line that
//     stays high, as a peripheral that is still ready keeps it, asks again every microsecond. A pulse that no enabled
//     channel selects is lost.
//   - SWREQ = 1 moves the block at once.
//   - Renode's USARTs and SPIs have no output for "ready to send". `transmitters` says how to see it for each such
//     request: "22=0x40013800:0x9,0x40013808:0x80,0x4001381C:0x80;..." is request 22, asserted while each address
//     reads with its mask's bits all set (UE and TE, DMAT, TXE). A waiting channel looks after 1, 2, 4, ... up to
//     1000 microseconds. A ready one gets a burst each microsecond, whatever its baud rate.
//   - Then the next linked-list item is loaded as CxLLR says, or the channel ends.
//
// Not modelled, and logged when firmware asks for it: triggers (TRIGPOL), 2D addressing and repeated blocks (BRC,
// TR3, BR2), peripheral flow control (PFREQ), byte and half-word exchange (SBX, DBX, DHX). Priorities, ports and
// security attributes have no effect. A burst takes no virtual time. An address counts as a bus error (DTEF, ULEF)
// when the platform has nothing there. A request that comes while a channel is suspended is served on resume.
//
// Planted fault, for checking that the firmware check catches a wrong model: faultIgnoresRequests (a block runs when
// its channel is enabled, as in Renode's own class).
//
using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.DMA
{
    public class BoardmanGpdma : IDoubleWordPeripheral, IKnownSize, IGPIOReceiver, INumberedGPIOOutput
    {
        public BoardmanGpdma(IMachine machine, int numberOfChannels, string transmitters = "", bool faultIgnoresRequests = false)
        {
            this.machine = machine;
            foreach(var entry in transmitters.Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries))
            {
                var parts = entry.Split('=', ',');
                this.transmitters[int.Parse(parts[0])] = parts.Skip(1).Select(p => p.Split(':')).
                    Select(p => new KeyValuePair<ulong, uint>(Convert.ToUInt64(p[0], 16), Convert.ToUInt32(p[1], 16))).ToArray();
            }
            FaultIgnoresRequests = faultIgnoresRequests;
            channels = Enumerable.Range(0, numberOfChannels).Select(i => new Channel(this, i)).ToArray();
            Connections = new ReadOnlyDictionary<int, IGPIO>(channels.ToDictionary(c => c.Number, c => (IGPIO)c.IRQ));
        }

        public void Reset()
        {
            shared.Clear();
            high.Clear();
            foreach(var c in channels) c.Reset();
        }

        public uint ReadDoubleWord(long offset)
        {
            if(Find(offset, out var channel, out var register))
            {
                return channel.Read(register);
            }
            if(offset == MaskedInterruptStatus)
            {
                return channels.Where(c => c.IRQ.IsSet).Aggregate(0u, (m, c) => m | 1u << c.Number);
            }
            return shared.TryGetValue(offset, out var v) ? v : 0;
        }

        public void WriteDoubleWord(long offset, uint value)
        {
            if(Find(offset, out var channel, out var register))
            {
                channel.Write(register, value);
            }
            else if(offset < MaskedInterruptStatus)
            {
                shared[offset] = value;             // SECCFGR, PRIVCFGR, RCFGLOCKR: kept, without effect
            }
            else
            {
                this.LogUnhandledWrite(offset, value);
            }
        }

        public void OnGPIO(int request, bool value)
        {
            if(!value)
            {
                high.Remove(request);
                return;
            }
            high.Add(request);
            foreach(var c in channels.Where(c => c.WaitsFor(request)))
            {
                c.Request();
            }
        }

        public long Size => 0x1000;
        public IReadOnlyDictionary<int, IGPIO> Connections { get; }

        private bool Find(long offset, out Channel channel, out long register)
        {
            var index = (offset - FirstChannel) / ChannelStep;
            register = (offset - FirstChannel) % ChannelStep;
            channel = offset >= FirstChannel && index < channels.Length ? channels[index] : null;
            return channel != null;
        }

        private bool Mapped(ulong address) => machine.SystemBus.WhatPeripheralIsAt(address) != null;

        // A request line that is high now, or a transmitter that is ready to take data.
        private bool Asserted(int request) => high.Contains(request) || (transmitters.TryGetValue(request, out var bits)
            && bits.All(b => (machine.SystemBus.ReadDoubleWord(b.Key) & b.Value) == b.Value));

        private bool FaultIgnoresRequests { get; }

        private readonly IMachine machine;
        private readonly Channel[] channels;
        private readonly HashSet<int> high = new HashSet<int>();        // request lines that are high now
        private readonly Dictionary<int, KeyValuePair<ulong, uint>[]> transmitters = new Dictionary<int, KeyValuePair<ulong, uint>[]>();
        private readonly Dictionary<long, uint> shared = new Dictionary<long, uint>();

        private const long MaskedInterruptStatus = 0x0C;
        private const long FirstChannel = 0x50;
        private const long ChannelStep = 0x80;

        private class Channel
        {
            public Channel(BoardmanGpdma parent, int number)
            {
                this.parent = parent;
                Number = number;
                IRQ = new GPIO();
            }

            public void Reset()
            {
                registers.Clear();
                control = 0;
                flags = 0;
                remaining = 0;
                EndTransfer();
                UpdateInterrupt();
            }

            public uint Read(long register)
            {
                switch(register)
                {
                case FlagClear:
                    return 0;
                case Status:
                    return flags | (Running ? 0u : Idle);
                case Control:
                    return control;
                case Block1:
                    return (this[Block1] & ~0xFFFFu) | (uint)remaining;
                default:
                    return this[register];
                }
            }

            public void Write(long register, uint value)
            {
                switch(register)
                {
                case FlagClear:
                    flags &= ~value;
                    UpdateInterrupt();
                    return;
                case Status:
                    return;
                case Control:
                    WriteControl(value);
                    return;
                }
                if(Enabled)
                {
                    parent.Log(LogLevel.Warning, "channel {0}: write 0x{1:X} to register 0x{2:X} while enabled: ignored",
                        Number, value, register);
                    return;
                }
                this[register] = value;
                if(register == Block1)
                {
                    remaining = (int)(value & 0xFFFF);
                }
            }

            public bool WaitsFor(int request) => Enabled && !SoftwareRequest && RequestSelect == request;

            // A peripheral's request. One that comes while another is served (the transfer itself can raise it), or
            // while the next item is loaded, waits.
            public void Request()
            {
                requests++;
                pause = 1;
                Serve();
            }

            public int Number { get; }
            public GPIO IRQ { get; }

            private void WriteControl(uint value)
            {
                if((value & ResetBit) != 0)
                {
                    control = value & ~(EnableBit | ResetBit | SuspendBit);
                    EndTransfer();
                    UpdateInterrupt();
                    return;
                }
                var starts = !Enabled && (value & EnableBit) != 0;
                var resumes = Enabled && (control & SuspendBit) != 0 && (value & SuspendBit) == 0;
                var suspends = Enabled && (control & SuspendBit) == 0 && (value & SuspendBit) != 0;
                control = (value & ~EnableBit) | (control & EnableBit) | (value & EnableBit);    // writing EN = 0 does nothing
                if(suspends)
                {
                    flags |= Suspended;
                }
                if(starts)
                {
                    loadedBlock = false;
                    halfDone = false;
                    Begin();
                }
                else if(resumes)
                {
                    Go();
                }
                UpdateInterrupt();
            }

            // The item in the registers: checked, then run, or left waiting for its peripheral.
            private void Begin()
            {
                loading = false;
                var wrong = SettingError();
                if(wrong != null)
                {
                    parent.Log(LogLevel.Warning, "channel {0}: user setting error: {1}", Number, wrong);
                    flags |= SettingErrorFlag;
                    Disable();
                    return;
                }
                foreach(var what in NotModelled())
                {
                    parent.Log(LogLevel.Warning, "channel {0}: {1} is not modelled and has no effect", Number, what);
                }
                blockSize = remaining;
                pause = 1;
                if(remaining == 0)
                {
                    ItemDone(false);                     // no data: only the link
                    return;
                }
                Go();
            }

            private void Go()
            {
                if(!Running)
                {
                    return;
                }
                if(SoftwareRequest || parent.FaultIgnoresRequests)
                {
                    Move(int.MaxValue, int.MaxValue);
                }
                else if(requests == 0 && parent.Asserted(RequestSelect))      // not one already counted when it rose
                {
                    Request();
                }
                else
                {
                    Serve();
                }
            }

            private void Serve()
            {
                if(serving)
                {
                    return;
                }
                serving = true;
                while(requests > 0 && WaitsForHardware)
                {
                    requests--;
                    Move(BlockRequest || DestinationRequest ? int.MaxValue : SourceBurst,
                        !BlockRequest && DestinationRequest ? DestinationBurst : int.MaxValue);
                }
                serving = false;
                if(!WaitsForHardware)
                {
                    return;
                }
                if(parent.Asserted(RequestSelect))
                {
                    AMomentLater(LookAgain);     // many peripherals pulse their line, so it is high at this moment either way
                }
                else if(parent.transmitters.ContainsKey(RequestSelect))
                {
                    AMomentLater(LookAgain, pause);
                    pause = Math.Min(2 * pause, 1000);
                }
            }

            private void LookAgain()
            {
                if(Running && requests == 0 && parent.Asserted(RequestSelect)) Request();
                else Serve();
            }

            // Runs unless the item or the channel has ended by then.
            private void AMomentLater(Action action, ulong microseconds = 1)
            {
                var mine = ++run;
                parent.machine.ScheduleAction(TimeInterval.FromMicroseconds(microseconds), _ =>
                {
                    if(mine == run && Enabled) action();
                });
            }

            // Move data until a number of source or destination beats is reached, or the block ends.
            private void Move(int sourceBeats, int destinationBeats)
            {
                while(destinationBeats > 0 && (beats.Count > 0 || (sourceBeats > 0 && remaining > 0)))
                {
                    if(beats.Count == 0)
                    {
                        if(!ReadBeat(this[Source], SourceWidth, out var data))
                        {
                            Fail(TransferError, "nothing to read at", this[Source]);
                            return;
                        }
                        if((this[Transfer1] & SourceIncrement) != 0)
                        {
                            this[Source] += (uint)SourceWidth;
                        }
                        remaining -= SourceWidth;
                        sourceBeats--;
                        foreach(var b in Convert(data)) beats.Enqueue(b);
                    }
                    // a source request's burst is written out whole; a destination request takes its own burst
                    while(beats.Count > 0 && destinationBeats > 0)
                    {
                        if(!WriteBeat(this[Destination], beats.Dequeue()))
                        {
                            Fail(TransferError, "nothing to write to at", this[Destination]);
                            return;
                        }
                        if((this[Transfer1] & DestinationIncrement) != 0)
                        {
                            this[Destination] += (uint)DestinationWidth;
                        }
                        destinationBeats--;
                    }
                    if(!halfDone && beats.Count == 0 && remaining <= blockSize / 2)
                    {
                        halfDone = true;
                        if(EventMode != EventAtEnd || Last)
                        {
                            flags |= HalfDone;
                        }
                    }
                }
                if(remaining == 0 && beats.Count == 0)
                {
                    ItemDone(true);
                }
                UpdateInterrupt();
            }

            private void Fail(uint flag, string what, uint address)
            {
                parent.Log(LogLevel.Warning, "channel {0}: bus error: {1} 0x{2:X}", Number, what, address);
                flags |= flag;
                Disable();
            }

            // A source beat as destination beats (CxTR1.PAM): one, padded, sign-extended or cut; or packed bytes.
            private IEnumerable<byte[]> Convert(byte[] data)
            {
                var wide = DestinationWidth;
                var mode = this[Transfer1] >> 11 & 3;
                if(wide == data.Length)
                {
                    return new[] { data };
                }
                if(mode >= 2)
                {
                    fifo.AddRange(data);
                    var packed = new List<byte[]>();
                    while(fifo.Count >= wide)
                    {
                        packed.Add(fifo.GetRange(0, wide).ToArray());
                        fifo.RemoveRange(0, wide);
                    }
                    return packed;
                }
                if(wide < data.Length)
                {
                    return new[] { (mode == 0 ? data.Take(wide) : data.Skip(data.Length - wide)).ToArray() };
                }
                var pad = mode == 1 && (data[data.Length - 1] & 0x80) != 0 ? (byte)0xFF : (byte)0;
                return new[] { data.Concat(Enumerable.Repeat(pad, wide - data.Length)).ToArray() };
            }

            // The block is done: events, then the next item or the end of the channel (CxLLR, CxCR.LSM).
            private void ItemDone(bool moved)
            {
                var last = Last;
                var mode = EventMode;                    // this item's, not the next one's
                if(moved && mode < EventAtItem)
                {
                    flags |= Complete;
                }
                if(!last && !LoadNext())
                {
                    return;
                }
                if((mode == EventAtItem && (moved || !last)) || (mode == EventAtEnd && last))
                {
                    flags |= Complete;
                }
                if(last || (control & StepMode) != 0)
                {
                    Disable();
                    return;
                }
                halfDone = false;
                loading = true;
                AMomentLater(Begin);                     // later: a list that never ends must not hold the simulation here
            }

            private bool LoadNext()
            {
                var link = this[Link];
                var address = (ulong)((this[LinkBase] & 0xFFFF0000) | (link & 0xFFFC));
                foreach(var item in LinkOrder)
                {
                    if((link & item.Key) != 0)
                    {
                        if(!parent.Mapped(address))
                        {
                            Fail(LinkError, "no linked-list item at", (uint)address);
                            return false;
                        }
                        this[item.Value] = parent.machine.SystemBus.ReadDoubleWord(address);
                        address += 4;
                    }
                }
                remaining = (int)(this[Block1] & 0xFFFF);        // loaded, or restored to what was programmed
                loadedBlock = (link & UpdateBlock) != 0;
                return true;
            }

            private void Disable()
            {
                control &= ~(EnableBit | SuspendBit);
                EndTransfer();
                UpdateInterrupt();
            }

            private void EndTransfer()
            {
                run++;
                requests = 0;
                loading = false;
                fifo.Clear();
                beats.Clear();
            }

            private string SettingError()
            {
                if((this[Transfer1] & 3) == 3 || (this[Transfer1] >> 16 & 3) == 3) return "a data width of 8 bytes";
                if(remaining == 0 && (loadedBlock || (this[Link] & UpdateBlock) == 0)) return "a block of no data";
                if(remaining % SourceWidth != 0) return "the block is not a multiple of the source width";
                if(this[Source] % SourceWidth != 0) return "the source address is not aligned to its width";
                if(this[Destination] % DestinationWidth != 0) return "the destination address is not aligned to its width";
                if((this[Transfer1] >> 11 & 2) != 0 && remaining % DestinationWidth != 0)
                {
                    return "a packed block is not a multiple of the destination width";
                }
                return null;
            }

            private IEnumerable<string> NotModelled()
            {
                var polarity = this[Transfer2] >> 24 & 3;
                if(polarity == 1 || polarity == 2) yield return "the trigger (TRIGPOL)";
                if((this[Transfer2] & 1u << 12) != 0 && !SoftwareRequest) yield return "peripheral flow control (PFREQ)";
                if((this[Block1] & 0x07FF0000) != 0) yield return "the repeated block (BRC)";
                if(this[Transfer3] != 0 || this[Block2] != 0) yield return "2D addressing (TR3, BR2)";
                if((this[Transfer1] & (1u << 13 | 1u << 26 | 1u << 27)) != 0) yield return "byte exchange (SBX, DBX, DHX)";
            }

            private bool ReadBeat(ulong address, int width, out byte[] data)
            {
                data = null;
                if(!parent.Mapped(address)) return false;
                var bus = parent.machine.SystemBus;
                var v = width == 1 ? bus.ReadByte(address) : width == 2 ? bus.ReadWord(address) : bus.ReadDoubleWord(address);
                data = BitConverter.GetBytes(v).Take(width).ToArray();
                return true;
            }

            private bool WriteBeat(ulong address, byte[] data)
            {
                if(!parent.Mapped(address)) return false;
                var bus = parent.machine.SystemBus;
                switch(data.Length)
                {
                case 1:
                    bus.WriteByte(address, data[0]);
                    break;
                case 2:
                    bus.WriteWord(address, BitConverter.ToUInt16(data, 0));
                    break;
                default:
                    bus.WriteDoubleWord(address, BitConverter.ToUInt32(data, 0));
                    break;
                }
                return true;
            }

            private void UpdateInterrupt()
            {
                IRQ.Set((flags & control & InterruptFlags) != 0);      // each flag's enable has its bit number
            }

            private uint this[long register]
            {
                get => registers.TryGetValue(register, out var v) ? v : 0;
                set => registers[register] = value;
            }

            private bool Enabled => (control & EnableBit) != 0;
            private bool Running => Enabled && (control & SuspendBit) == 0;
            private bool WaitsForHardware => Running && !loading && !SoftwareRequest && (remaining > 0 || beats.Count > 0);
            private bool Last => this[Link] == 0;
            private bool SoftwareRequest => (this[Transfer2] & 1u << 9) != 0;
            private bool DestinationRequest => (this[Transfer2] & 1u << 10) != 0;
            private bool BlockRequest => (this[Transfer2] & 1u << 11) != 0;
            private int RequestSelect => (int)(this[Transfer2] & 0xFF);
            private uint EventMode => this[Transfer2] >> 30;
            private int SourceWidth => 1 << (int)(this[Transfer1] & 3);
            private int DestinationWidth => 1 << (int)(this[Transfer1] >> 16 & 3);
            private int SourceBurst => (int)(this[Transfer1] >> 4 & 0x3F) + 1;
            private int DestinationBurst => (int)(this[Transfer1] >> 20 & 0x3F) + 1;

            private uint control;
            private uint flags;
            private int remaining;                       // BNDT, counting down
            private int blockSize;
            private bool halfDone;
            private bool serving;
            private bool loading;                        // between two linked-list items
            private bool loadedBlock;                    // the last item loaded gave the block size
            private int requests;
            private ulong pause = 1;                     // microseconds until a transmitter is looked at again
            private int run;                             // a scheduled start counts only if nothing ended it since

            private readonly BoardmanGpdma parent;
            private readonly List<byte> fifo = new List<byte>();                    // bytes being packed
            private readonly Queue<byte[]> beats = new Queue<byte[]>();             // read, and not written yet
            private readonly Dictionary<long, uint> registers = new Dictionary<long, uint>();

            // offsets from the channel's first register, CxLBAR
            private const long LinkBase = 0x00;
            private const long FlagClear = 0x0C;
            private const long Status = 0x10;
            private const long Control = 0x14;
            private const long Transfer1 = 0x40;
            private const long Transfer2 = 0x44;
            private const long Block1 = 0x48;
            private const long Source = 0x4C;
            private const long Destination = 0x50;
            private const long Transfer3 = 0x54;
            private const long Block2 = 0x58;
            private const long Link = 0x7C;

            // CxLLR's update bits, in the order the item's words have in memory
            private static readonly KeyValuePair<uint, long>[] LinkOrder =
            {
                new KeyValuePair<uint, long>(1u << 31, Transfer1),
                new KeyValuePair<uint, long>(1u << 30, Transfer2),
                new KeyValuePair<uint, long>(1u << 29, Block1),
                new KeyValuePair<uint, long>(1u << 28, Source),
                new KeyValuePair<uint, long>(1u << 27, Destination),
                new KeyValuePair<uint, long>(1u << 26, Transfer3),
                new KeyValuePair<uint, long>(1u << 25, Block2),
                new KeyValuePair<uint, long>(1u << 16, Link),
            };

            private const uint EnableBit = 1u << 0;
            private const uint ResetBit = 1u << 1;
            private const uint SuspendBit = 1u << 2;
            private const uint StepMode = 1u << 16;
            private const uint UpdateBlock = 1u << 29;          // CxLLR.UB1

            private const uint Idle = 1u << 0;
            private const uint Complete = 1u << 8;
            private const uint HalfDone = 1u << 9;
            private const uint TransferError = 1u << 10;
            private const uint LinkError = 1u << 11;
            private const uint SettingErrorFlag = 1u << 12;
            private const uint Suspended = 1u << 13;
            private const uint InterruptFlags = 0x7F00;

            private const uint SourceIncrement = 1u << 3;
            private const uint DestinationIncrement = 1u << 19;

            private const uint EventAtItem = 2;          // CxTR2.TCEM: 0 and 1 are at each block's end
            private const uint EventAtEnd = 3;
        }
    }
}

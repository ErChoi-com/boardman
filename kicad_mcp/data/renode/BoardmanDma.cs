//
// The DMA controllers of the STM32 that move one item for each request: the one with channels (F0, F1, L0: RM0091 chapter 10, RM0008
// chapter 13, RM0376 chapter 11) and the one with streams (F4, F7, H7: RM0090 chapter 10, RM0385 chapter 8, RM0433 chapter 15). It stands in
// for Renode's DMA.STM32G0DMA and DMA.STM32DMA, which copy a whole block to a peripheral at once instead of one item for each of its
// requests; the second has no circular mode, no half-transfer flag and no selection of the request either.
//
// Inputs: 16 * request + channel (from 0). `select` says where a channel takes its request number from: "none" (each channel takes every line
// wired to it), "cselr" (four bits for each channel at 0xA8), "chsel" (CR's bits from 25 on). Outputs: each channel's interrupt, from 0.
// Renode's USARTs, SPIs and I2Cs have no output for "ready to send". `transmitters` says how to see it for each such request:
// "67=0x40004414:0x80,0x40004400:0x80;..." is input 67, asserted while each address reads with its mask's bits all set (CR3.DMAT, SR.TXE).
// `gates`: lines that count only while a register says so (an F0 moves some requests to another channel by SYSCFG_CFGR1):
// "18=0x40010000:0x200:0x0;..." is input 18, taken while that address, masked, has that value.
// A channel that waits for one looks after 1, 2, 4, ... up to 1000 microseconds; one that is ready gets an item each microsecond, whatever
// its baud rate.
//
// Not modelled: priorities, bursts of a stream (an item for each request, as a peripheral that asks again until it has its burst gets
// them), the FIFO's error flags, peripheral flow control (PFCTRL, logged). A transfer takes no virtual time.
//
// SPDX-License-Identifier: MIT
//
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.DMA
{
    [AllowedTranslations(AllowedTranslation.ByteToDoubleWord | AllowedTranslation.WordToDoubleWord)]
    public class BoardmanDma : IDoubleWordPeripheral, IKnownSize, IGPIOReceiver, INumberedGPIOOutput, IDMA
    {
        public BoardmanDma(IMachine machine, int numberOfChannels, string select = "none", string transmitters = "", string gates = "")
        {
            this.machine = machine;
            if(!new[] { "none", "cselr", "chsel" }.Contains(select))
            {
                throw new Exceptions.ConstructionException($"select is none, cselr or chsel, not {select}");
            }
            this.select = select;
            streams = select == "chsel";
            foreach(var entry in transmitters.Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries))
            {
                var parts = entry.Split('=', ',');
                var line = int.Parse(parts[0], CultureInfo.InvariantCulture);
                if(!this.transmitters.TryGetValue(line, out var ready))
                {
                    this.transmitters[line] = ready = new List<KeyValuePair<ulong, uint>[]>();
                }
                ready.Add(parts.Skip(1).Select(p => p.Split(':')).
                    Select(p => new KeyValuePair<ulong, uint>(Convert.ToUInt64(p[0], 16), Convert.ToUInt32(p[1], 16))).ToArray());
            }
            foreach(var entry in gates.Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries))
            {
                var parts = entry.Split('=', ':');
                this.gates[int.Parse(parts[0], CultureInfo.InvariantCulture)] = Tuple.Create(Convert.ToUInt64(parts[1], 16), Convert.ToUInt32(parts[2], 16), Convert.ToUInt32(parts[3], 16));
            }
            channels = Enumerable.Range(0, numberOfChannels).Select(i => new Channel(this, i)).ToArray();
            Connections = channels.ToDictionary(c => c.Number, c => (IGPIO)c.IRQ);
        }

        public void Reset()
        {
            selection = 0;
            high.Clear();
            foreach(var c in channels) c.Reset();
        }

        public uint ReadDoubleWord(long offset)
        {
            if(Find(offset, out var channel, out var register))
            {
                return channel.Read(register);
            }
            if(offset == Selection && select == "cselr")
            {
                return selection;
            }
            var first = streams ? (offset == 4 ? 4 : 0) : 0;
            if(offset == 0 || streams && offset == 4)
            {
                return channels.Where(c => streams ? c.Number / 4 * 4 == first : true).Aggregate(0u, (v, c) => v | c.Flags << FlagsAt(c.Number));
            }
            return 0;                       // the clear registers are write-only
        }

        public void WriteDoubleWord(long offset, uint value)
        {
            if(Find(offset, out var channel, out var register))
            {
                channel.Write(register, value);
            }
            else if(offset == Selection && select == "cselr")
            {
                selection = value;
                foreach(var c in channels) c.Serve();
            }
            else if(streams ? offset == 8 || offset == 12 : offset == 4)
            {
                foreach(var c in channels.Where(c => !streams || c.Number / 4 == (offset - 8) / 4))
                {
                    c.Clear(value >> FlagsAt(c.Number) & (streams ? 0x3Du : 0xFu));
                }
            }
            else
            {
                this.LogUnhandledWrite(offset, value);
            }
        }

        // A request line. One that is high when its channel is switched on is served then.
        public void OnGPIO(int number, bool value)
        {
            if(!value)
            {
                high.Remove(number);
                return;
            }
            high.Add(number);
            var channel = number % 16;
            if(channel < channels.Length && channels[channel].Takes(number))
            {
                channels[channel].Request();
            }
        }

        // For the peripherals that call their controller instead of raising a line (Renode's ADCs); they count channels from 1.
        public void RequestTransfer(int channel)
        {
            if(channel >= 1 && channel <= channels.Length)
            {
                channels[channel - 1].Request();
            }
        }

        public int NumberOfChannels => channels.Length;
        public long Size => 0x400;
        public IReadOnlyDictionary<int, IGPIO> Connections { get; }

        private bool Find(long offset, out Channel channel, out long register)
        {
            long first = streams ? 0x10 : 0x08, step = streams ? 0x18 : 0x14;
            var index = (offset - first) / step;
            register = (offset - first) % step;
            channel = offset >= first && index < channels.Length ? channels[index] : null;
            return channel != null;
        }

        private int FlagsAt(int channel) => streams ? new[] { 0, 6, 16, 22 }[channel % 4] : 4 * channel;

        private bool Ready(int line) => transmitters.TryGetValue(line, out var any)
            && any.Any(bits => bits.All(b => (machine.SystemBus.ReadDoubleWord(b.Key) & b.Value) == b.Value));

        private bool Open(int line) => !gates.TryGetValue(line, out var g) || (machine.SystemBus.ReadDoubleWord(g.Item1) & g.Item2) == g.Item3;

        private uint selection;
        private readonly IMachine machine;
        private readonly string select;
        private readonly bool streams;
        private readonly Channel[] channels;
        private readonly HashSet<int> high = new HashSet<int>();
        private readonly Dictionary<int, List<KeyValuePair<ulong, uint>[]>> transmitters = new Dictionary<int, List<KeyValuePair<ulong, uint>[]>>();

        private readonly Dictionary<int, Tuple<ulong, uint, uint>> gates = new Dictionary<int, Tuple<ulong, uint, uint>>();

        private const long Selection = 0xA8;

        private class Channel
        {
            public Channel(BoardmanDma parent, int number)
            {
                this.parent = parent;
                Number = number;
            }

            public void Reset()
            {
                run++;
                control = count = loaded = peripheral = memory = memory1 = Flags = 0;
                fifoControl = 0x21;
                requests = 0;
                fifo.Clear();
                IRQ.Set(false);
            }

            public uint Read(long register)
            {
                switch(register)
                {
                case 0x00: return control;
                case 0x04: return count;
                case 0x08: return peripheral;
                case 0x0C: return memory;
                case 0x10: return memory1;
                default: return fifoControl;
                }
            }

            public void Write(long register, uint value)
            {
                if(register == 0)
                {
                    WriteControl(value);
                    return;
                }
                if(register == 0x0C && Streams && DoubleBuffer && Enabled && SecondBuffer)
                {
                    memory = value;                 // the buffer that isn't in use may be given anew
                    return;
                }
                if(register == 0x10 && Streams && DoubleBuffer && Enabled && !SecondBuffer)
                {
                    memory1 = value;
                    return;
                }
                if(Enabled)
                {
                    parent.Log(LogLevel.Warning, "channel {0}: write 0x{1:X} to register 0x{2:X} while enabled: ignored", Number, value, register);
                    return;
                }
                switch(register)
                {
                case 0x04:
                    count = value & 0xFFFF;
                    break;
                case 0x08:
                    peripheral = value;
                    break;
                case 0x0C:
                    memory = value;
                    break;
                case 0x10:
                    memory1 = value;
                    break;
                default:
                    fifoControl = value;
                    break;
                }
            }

            public void Clear(uint which)
            {
                Flags &= ~(!Streams && (which & 1) != 0 ? 0xFu : which);
                if(!Streams && (Flags & 0xE) == 0) Flags = 0;
                Interrupt();
            }

            public bool Takes(int line) => line % 16 == Number && (parent.select == "none" ? parent.Open(line) : line / 16 == Selected);

            public void Request()
            {
                if(!Waits)
                {
                    return;
                }
                requests++;
                Serve();                // a transmitter on the same channel is asked as seldom as before: each look costs as much as thousands of instructions
            }

            // Moves an item for each request there is, then looks for the next.
            public void Serve()
            {
                if(serving)
                {
                    return;
                }
                serving = true;
                while(requests > 0 && Waits)
                {
                    requests--;
                    Move();
                }
                serving = false;
                if(!Waits || !parent.transmitters.Keys.Any(Takes))
                {
                    return;
                }
                var ready = Ready;
                pause = ready ? 1 : Math.Min(2 * pause, 1000);
                var mine = ++run;
                parent.machine.ScheduleAction(TimeInterval.FromMicroseconds(pause), _ =>
                {
                    if(mine != run || !Waits)
                    {
                        return;
                    }
                    if(Ready) requests++;
                    Serve();
                });
            }

            public int Number { get; }
            public GPIO IRQ { get; } = new GPIO();

            // Channels: GIF, TCIF, HTIF, TEIF. Streams: FEIF, -, DMEIF, TEIF, HTIF, TCIF.
            public uint Flags { get; private set; }

            private void WriteControl(uint value)
            {
                var starts = !Enabled && (value & 1) != 0;
                var stops = Enabled && (value & 1) == 0;
                control = value;
                if(stops)
                {
                    run++;
                    requests = 0;
                    if(Streams) Flags |= Done;      // switching a stream off sets its flag
                }
                if(starts)
                {
                    Begin();
                }
                Interrupt();
            }

            private void Begin()
            {
                loaded = count;
                done = written = 0;
                requests = 0;
                pause = 1;
                fifo.Clear();
                if(Streams && (control & 1 << 5) != 0)
                {
                    parent.Log(LogLevel.Warning, "stream {0}: the peripheral as flow controller (PFCTRL) is not modelled: NDTR counts", Number);
                }
                if(MemoryToMemory)
                {
                    while(Enabled && count > 0 && !(Circular && done >= loaded)) Move();
                    return;
                }
                if(parent.high.Any(Takes))
                {
                    requests = 1;
                }
                Serve();
            }

            private void Move()
            {
                int wide = PeripheralWidth, narrow = Streams && (fifoControl & 4) == 0 && !MemoryToMemory ? wide : MemoryWidth;
                var packs = Streams;                // a stream packs and unpacks; a channel pads and cuts
                var outside = peripheral + (PeripheralSteps ? done * PeripheralStep(wide) : 0);
                var buffer = Streams && DoubleBuffer && SecondBuffer ? memory1 : memory;
                bool well;
                if(ToMemory)
                {
                    well = ReadItem(outside, wide, out var data);
                    if(well && packs)
                    {
                        fifo.AddRange(data);
                        while(well && (fifo.Count >= narrow || count == 1 && fifo.Count > 0))
                        {
                            var size = Math.Min(narrow, fifo.Count);
                            well = WriteItem(buffer + (MemorySteps ? written : 0), fifo.Take(size).ToArray());
                            fifo.RemoveRange(0, size);
                            written += (uint)size;
                        }
                    }
                    else if(well)
                    {
                        well = WriteItem(buffer + (MemorySteps ? done * (uint)narrow : 0), Fit(data, narrow));
                    }
                }
                else
                {
                    byte[] data;
                    if(packs)
                    {
                        well = true;
                        while(well && fifo.Count < wide)
                        {
                            well = ReadItem(buffer + (MemorySteps ? written : 0), narrow, out var more);
                            if(well) fifo.AddRange(more);
                            written += (uint)narrow;
                        }
                        data = fifo.Take(wide).ToArray();
                        fifo.RemoveRange(0, Math.Min(wide, fifo.Count));
                    }
                    else
                    {
                        well = ReadItem(buffer + (MemorySteps ? done * (uint)narrow : 0), narrow, out data);
                        if(well) data = Fit(data, wide);
                    }
                    well = well && WriteItem(outside, data);
                }
                if(!well)
                {
                    parent.Log(LogLevel.Warning, "channel {0}: there is nothing at 0x{1:X} or 0x{2:X}: a transfer error", Number, outside, buffer);
                    Flags |= Streams ? 8u : 9u;
                    control &= ~1u;
                    Interrupt();
                    return;
                }
                done++;
                count--;
                if(done == loaded / 2)              // of an odd number the smaller half
                {
                    Flags |= Streams ? 0x10u : 5u;
                }
                if(count == 0)
                {
                    Flags |= Done;
                    if(Circular || Streams && DoubleBuffer)
                    {
                        count = loaded;
                        done = written = 0;
                        fifo.Clear();
                        if(Streams && DoubleBuffer) control ^= 1 << 19;
                    }
                    else
                    {
                        written = 0;
                        run++;
                        if(Streams) control &= ~1u;     // a channel stays enabled, and moves nothing more
                    }
                }
                Interrupt();
            }

            private static byte[] Fit(byte[] data, int width) =>
                data.Length >= width ? data.Take(width).ToArray() : data.Concat(new byte[width - data.Length]).ToArray();

            private bool ReadItem(uint address, int width, out byte[] data)
            {
                var bus = parent.machine.SystemBus;
                data = null;
                if(bus.WhatPeripheralIsAt(address) == null)
                {
                    return false;
                }
                var v = width == 1 ? bus.ReadByte(address) : width == 2 ? bus.ReadWord(address) : bus.ReadDoubleWord(address);
                data = BitConverter.GetBytes(v).Take(width).ToArray();
                return true;
            }

            private bool WriteItem(uint address, byte[] data)
            {
                var bus = parent.machine.SystemBus;
                if(bus.WhatPeripheralIsAt(address) == null)
                {
                    return false;
                }
                switch(data.Length)
                {
                case 1:
                    bus.WriteByte(address, data[0]);
                    break;
                case 2:
                    bus.WriteWord(address, BitConverter.ToUInt16(data, 0));
                    break;
                case 4:
                    bus.WriteDoubleWord(address, BitConverter.ToUInt32(data, 0));
                    break;
                default:                            // the end of a stream's FIFO, three bytes of a word
                    for(var i = 0; i < data.Length; i++) bus.WriteByte(address + (uint)i, data[i]);
                    break;
                }
                return true;
            }

            private void Interrupt()
            {
                var on = Streams
                    ? (Flags & 4) != 0 && (control & 2) != 0 || (Flags & 8) != 0 && (control & 4) != 0
                        || (Flags & 0x10) != 0 && (control & 8) != 0 || (Flags & 0x20) != 0 && (control & 0x10) != 0
                    : (Flags & control & 0xE) != 0;
                IRQ.Set(on);
            }

            private bool Streams => parent.streams;
            private bool Enabled => (control & 1) != 0;
            private bool Waits => Enabled && count > 0 && !MemoryToMemory;
            private uint Selected => Streams ? control >> 25 & 15 : parent.select == "cselr" ? parent.selection >> 4 * Number & 15 : 0;
            private bool Ready => parent.transmitters.Keys.Any(line => Takes(line) && parent.Ready(line));
            private uint Done => Streams ? 0x20u : 3u;
            private bool MemoryToMemory => Streams ? (control >> 6 & 3) == 2 : (control & 1 << 14) != 0;
            private bool ToMemory => Streams ? (control >> 6 & 3) != 1 : (control & 1 << 4) == 0;
            private bool Circular => (control & (Streams ? 1u << 8 : 1u << 5)) != 0;
            private bool PeripheralSteps => (control & (Streams ? 1u << 9 : 1u << 6)) != 0;
            private bool MemorySteps => (control & (Streams ? 1u << 10 : 1u << 7)) != 0;
            private int PeripheralWidth => 1 << (int)(control >> (Streams ? 11 : 8) & 3);
            private int MemoryWidth => 1 << (int)(control >> (Streams ? 13 : 10) & 3);
            private uint PeripheralStep(int width) => Streams && (control & 1 << 15) != 0 ? 4u : (uint)width;
            private bool DoubleBuffer => (control & 1 << 18) != 0;
            private bool SecondBuffer => (control & 1 << 19) != 0;

            private uint control, count, loaded, done, written, peripheral, memory, memory1, fifoControl = 0x21;
            private int requests, run;
            private ulong pause = 1;
            private bool serving;
            private readonly List<byte> fifo = new List<byte>();
            private readonly BoardmanDma parent;
        }
    }
}

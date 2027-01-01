//
// The I2C of the STM32F1, F2, F4 and L1 as a master, written to RM0008 chapter 26 and RM0090 chapter 27. It stands in for Renode's
// I2C.STM32F1_I2C, in which a byte takes eight cycles of the bus clock in place of nine bits of SCL: at 8 MHz that is 1 us for 90, so the next byte
// was there before the program had said that it wants no more, and a STOP with a START set beside it was never sent.
//
// One thing at a time is on the bus (a START, an address, a byte, a STOP), for as long as CCR makes it. The flags change when it is over. DR and
// the shift register are two places, as in the chip: BTF is set when both wait for the program, and SCL stands still until then.
// What a part is written reaches it at the next START or STOP, in one piece, as Renode's parts expect it.
//
// Not modelled: the slave's side, SMBus, PEC and 10-bit addresses.
//
// SPDX-License-Identifier: MIT
//
using System;
using System.Collections.Generic;

using Antmicro.Renode.Core;
using Antmicro.Renode.Core.Structure;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.I2C
{
    [AllowedTranslations(AllowedTranslation.ByteToDoubleWord | AllowedTranslation.WordToDoubleWord)]
    public class BoardmanI2cF1 : SimpleContainer<II2CPeripheral>, IDoubleWordPeripheral, IKnownSize
    {
        public BoardmanI2cF1(IMachine machine) : base(machine)
        {
            this.machine = machine;
            machine.ClockSource.AddClockEntry(new ClockEntry(ulong.MaxValue, Nanoseconds, Over, this, "bus", false, workMode: WorkMode.OneShot));
            Reset();
        }

        public override void Reset()
        {
            Array.Clear(kept, 0, kept.Length);
            control1 = 0;
            Quiet();
        }

        public uint ReadDoubleWord(long offset)
        {
            switch((Registers)offset)
            {
            case Registers.Control1:
                return control1;
            case Registers.Data:
                return Take();
            case Registers.Status1:
                seen |= address;
                return (startSent ? 1u : 0) | (address ? 2u : 0) | (finished ? 4u : 0) | (received ? 1u << 6 : 0) | (empty ? 1u << 7 : 0) | (refused ? 1u << 10 : 0);
            case Registers.Status2:
                var value = (master ? 3u : 0) | (sends ? 4u : 0);
                if(address && seen)
                {
                    address = false;
                    connected = true;
                    empty = sends && !full;
                    Next();
                }
                return value;
            default:
                return offset / 4 < kept.Length ? kept[offset / 4] : 0;
            }
        }

        public void WriteDoubleWord(long offset, uint value)
        {
            switch((Registers)offset)
            {
            case Registers.Control1:
                control1 = value & 0xBFFB;
                if((value & 0x10FA) != 0) this.Log(LogLevel.Warning, "SMBus, PEC and the general call are not modelled");
                if((value & 1) == 0 || (value & SoftwareReset) != 0)
                {
                    control1 &= ~(Start | Stop | Acknowledge);
                    Quiet();
                    return;
                }
                surplus |= (control1 & Stop) != 0 && (kept[1] & DmaLast) == DmaLast;
                break;
            case Registers.Data:
                if(startSent)
                {
                    startSent = false;
                    shift = (byte)value;
                    Begin(Doing.Address, 9);
                }
                else if(master && sends)
                {
                    data = (byte)value;
                    full = true;
                    empty = finished = asked = false;
                }
                else
                {
                    this.Log(LogLevel.Warning, "0x{0:X} written to DR while nothing is being sent: lost", value);
                }
                break;
            case Registers.Status1:
                refused &= (value & 1 << 10) != 0;
                break;
            case Registers.Status2:
                return;
            default:
                if(offset / 4 < kept.Length) kept[offset / 4] = value;
                break;
            }
            Next();
        }

        public long Size => 0x400;

        public GPIO EventInterrupt { get; } = new GPIO();
        public GPIO ErrorInterrupt { get; } = new GPIO();
        public GPIO RxDMARequest { get; } = new GPIO();
        public GPIO TxDMARequest { get; } = new GPIO();

        private uint Take()
        {
            uint value = data;
            asked = false;
            if(waits)                       // the byte that stood in the shift register
            {
                data = shift;
                waits = false;
            }
            else
            {
                received = false;
            }
            finished = false;
            Next();
            return value;
        }

        // what the bus does next, if it does nothing
        private void Next()
        {
            if(doing == Doing.Nothing && (control1 & 1) != 0)
            {
                if((control1 & Stop) != 0 && !master)
                {
                    control1 &= ~Stop;
                }
                if((control1 & (Stop | Start)) != 0 && !fresh)          // right after the byte under way: one still in DR is dropped (ST's driver puts a 0 there)
                {
                    Deliver();
                    Begin((control1 & Stop) != 0 ? Doing.Stop : Doing.Start, 1);
                }
                else if(connected && sends && full)
                {
                    shift = data;
                    full = false;
                    empty = true;
                    Begin(Doing.Byte, 9);
                }
                else if(connected && !sends && more && !waits)
                {
                    fresh = false;
                    Begin(Doing.Byte, 9);
                }
            }
            Tell();
        }

        // what was on the bus is over
        private void Over()
        {
            var was = doing;
            doing = Doing.Nothing;
            switch(was)
            {
            case Doing.Start:
                control1 &= ~Start;
                startSent = master = true;
                connected = sends = empty = finished = full = fresh = false;
                break;
            case Doing.Address:
                coming.Clear();
                if(!TryGetByAddress(shift >> 1, out part))
                {
                    this.Log(LogLevel.Warning, "no part answers at 0x{0:X}", shift >> 1);
                    part = null;
                    refused = true;
                    break;
                }
                sends = (shift & 1) == 0;
                address = more = next = true;
                fresh = !sends;
                seen = false;
                break;
            case Doing.Byte:
                if(sends)
                {
                    sent.Add(shift);
                    finished = !full;
                    break;
                }
                var byHand = (control1 & Acknowledge) != 0;
                more = (control1 & Position) != 0 ? next : byHand;      // POS: ACK is for the byte after this one
                next = byHand;
                var value = Read();
                if(received)
                {
                    shift = value;
                    waits = finished = true;
                }
                else
                {
                    data = value;
                    received = true;
                }
                break;
            case Doing.Stop:
                control1 &= ~Stop;
                part?.FinishTransmission();
                master = connected = sends = empty = full = startSent = address = fresh = false;
                if(surplus)
                {
                    received = waits = surplus = false;
                }
                finished = waits;
                break;
            }
            Next();
        }

        private byte Read()
        {
            if(coming.Count == 0)
            {
                foreach(var b in part.Read(1)) coming.Enqueue(b);
            }
            return coming.Count > 0 ? coming.Dequeue() : (byte)0;
        }

        private void Deliver()
        {
            if(sent.Count > 0) part?.Write(sent.ToArray());
            sent.Clear();
        }

        private void Begin(Doing what, uint bits)
        {
            doing = what;
            if(machine.SystemBus.TryGetCurrentCPU(out var cpu))
            {
                cpu.SyncTime();
            }
            uint speed = kept[(int)Registers.ClockControl / 4], count = speed & 0xFFF, clock = kept[1] & 63;
            var cycles = count == 0 ? 10 * clock : (speed & 1u << 15) == 0 ? 2 * count : (speed & 1u << 14) == 0 ? 3 * count : 25 * count;
            var time = bits * (ulong)Math.Max(1, cycles) * 1000 / Math.Max(1, clock);
            machine.ClockSource.ExchangeClockEntryWith(Over, e => e.With(period: Math.Max(1, time), value: 0, enabled: true));
            if(EmulationManager.Instance.CurrentEmulation.TryGetExecutionContext(out _, out var running))
            {
                (running as IControllableCPU)?.RequestReturn();
            }
        }

        private void Quiet()
        {
            doing = Doing.Nothing;
            machine.ClockSource.ExchangeClockEntryWith(Over, e => e.With(value: 0, enabled: false));
            part = null;
            sent.Clear();
            coming.Clear();
            startSent = address = seen = finished = received = empty = refused = master = sends = connected = full = waits = asked = fresh = surplus = false;
            Tell();
        }

        private void Tell()
        {
            var on = kept[1];
            EventInterrupt.Set((on & 1 << 9) != 0 && (startSent || address || finished || (on & 1 << 10) != 0 && (empty || received)));
            ErrorInterrupt.Set((on & 1 << 8) != 0 && refused);
            if((on & 1 << 11) == 0 || asked || !(empty || received))
            {
                return;
            }
            asked = true;                   // once for each byte
            var line = received ? RxDMARequest : TxDMARequest;
            line.Set(true);
            line.Set(false);
        }

        private readonly IMachine machine;
        private readonly uint[] kept = new uint[10];        // CR2, OAR1, OAR2, CCR, TRISE, FLTR
        private readonly List<byte> sent = new List<byte>();
        private readonly Queue<byte> coming = new Queue<byte>();
        private II2CPeripheral part;
        private uint control1;
        private byte data, shift;
        private bool startSent, address, finished, received, empty, refused;        // SB, ADDR, BTF, RxNE, TxE, AF
        private bool master, sends, seen, connected;        // seen: SR1 read since ADDR was set; connected: an address was answered and ADDR cleared
        private bool full, waits;           // a byte to send in DR; one that came, in the shift register
        private bool more, next, asked;     // whether the last byte was acknowledged, and the next one will be with POS
        private bool fresh;                 // an address to read from was answered, and no byte has begun: the chip takes one before it stops
        private bool surplus;               // stopped with CR2.LAST: the DMA has had its last byte, and what came after it was refused on the chip
        private Doing doing;

        private enum Doing { Nothing, Start, Address, Byte, Stop }

        private const ulong Nanoseconds = 1000000000;
        private const uint Start = 1 << 8, Stop = 1 << 9, Acknowledge = 1 << 10, Position = 1 << 11, SoftwareReset = 1 << 15, DmaLast = 3 << 11;

        private enum Registers
        {
            Control1 = 0x00, Control2 = 0x04, OwnAddress1 = 0x08, OwnAddress2 = 0x0C, Data = 0x10, Status1 = 0x14, Status2 = 0x18, ClockControl = 0x1C,
            RiseTime = 0x20, NoiseFilter = 0x24
        }
    }
}

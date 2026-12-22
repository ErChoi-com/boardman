// STM32 full-speed USB device, as the STM32F042 / F072 have it, for Renode 1.17. (Other families' versions
// of this peripheral differ, in the pull-up and the packet memory's layout among others.)
//
// Renode's own USB.STM32_USB takes 32 bytes too few for a BL_SIZE=1 buffer, can't tell a host STALL from
// NAK, and has no SOF, suspend, resume or wakeup; its members are private, so it can't be extended.
// This one answers a host (TracewrightUsbHost) packet by packet: Setup / In / Out, each with its handshake.
//
// Not simulated: isochronous and double-buffered endpoints (an error is logged when firmware sets one
// up), LPM, battery-charger detection, bit errors.
using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.Memory;
using Antmicro.Renode.Peripherals.Timers;

namespace Antmicro.Renode.Peripherals.USB
{
    public enum TracewrightHandshake { Ack, Nak, Stall, None }

    public class TracewrightStm32Usb : IDoubleWordPeripheral, IWordPeripheral, IKnownSize
    {
        public TracewrightStm32Usb(IMachine machine, ArrayMemory packetMemory)
        {
            pma = packetMemory;
            IRQ = new GPIO();
            frameTimer = new LimitTimer(machine.ClockSource, 1000, this, "frame", 1, eventEnabled: true, enabled: false);
            frameTimer.LimitReached += Frame;
            Reset();
        }

        public void Reset()
        {
            Array.Clear(epr, 0, Endpoints);
            cntr = FRES | PDWN;
            istr = daddr = btable = bcdr = 0;
            frame = framesSinceReset = idleFrames = phaseFrames = 0;
            bus = Bus.Off;
            frameTimer.Enabled = false;
            UpdateInterrupt();
        }

        // ------------------------------------------------------------------ registers
        public uint ReadDoubleWord(long offset) => ReadWord(offset);

        public void WriteDoubleWord(long offset, uint value) => WriteWord(offset, (ushort)value);

        public ushort ReadWord(long offset)
        {
            if(offset >= 0 && offset < 4 * Endpoints)
            {
                return (offset & 3) == 0 ? epr[offset / 4] : (ushort)0;
            }
            switch(offset)
            {
            case 0x40: return cntr;
            case 0x44: return InterruptStatus();
            case 0x48:  // FNR: an idle bus is J (D+ high); a reset is SE0 and a resume K
                return (ushort)((bus == Bus.Off || bus == Bus.Reset || bus == Bus.Resume ? 0 : 0x8000)
                                | (bus == Bus.Running && framesSinceReset >= 2 ? 0x2000 : 0)
                                | (Math.Min(idleFrames, 3) << 11) | (frame & 0x7FF));
            case 0x4C: return daddr;
            case 0x50: return btable;
            case 0x58: return bcdr;
            case 0x42: case 0x46: case 0x4A: case 0x4E: case 0x52: case 0x5A: return 0;
            }
            this.Log(LogLevel.Error, "USB: read of a register that is not simulated: 0x{0:X}", offset);
            return 0;
        }

        public void WriteWord(long offset, ushort value)
        {
            if(offset >= 0 && offset < 4 * Endpoints)
            {
                if((offset & 3) == 0)
                {
                    WriteEndpoint((int)(offset / 4), value);
                }
                return;
            }
            switch(offset)
            {
            case 0x40:
                if((value & (LPMODE | L1RESUME | L1REQM)) != 0 && (cntr & value & (L1RESUME | L1REQM)) == 0
                   && (value & (L1RESUME | L1REQM)) != 0)
                {
                    this.Log(LogLevel.Error, "USB: link power management (L1) is not simulated");
                }
                var old = cntr;
                cntr = (ushort)(value & 0xFFBF);
                if((cntr & FRES) != 0 && (old & FRES) == 0)
                {
                    ResetState();
                }
                if((cntr & RESUME) != 0 && (old & RESUME) == 0 && bus == Bus.Idle && Attached)
                {
                    RemoteWakeup?.Invoke();
                }
                break;
            case 0x44:  // a 0 clears a flag, a 1 leaves it; CTR, DIR and EP_ID are read only
                istr &= (ushort)(value & ISTR_FLAGS);
                break;
            case 0x4C: daddr = (ushort)(value & 0xFF); break;
            case 0x50: btable = (ushort)(value & 0xFFF8); break;
            case 0x54:
                if((value & 1) != 0)
                {
                    this.Log(LogLevel.Error, "USB: link power management (LPMCSR) is not simulated");
                }
                break;
            case 0x58:
                if((value & 0x0F) != 0)
                {
                    this.Log(LogLevel.Error, "USB: battery-charger detection (BCDR) is not simulated");
                }
                bcdr = (ushort)(value & 0x800F);
                break;
            case 0x42: case 0x46: case 0x4A: case 0x4E: case 0x52: case 0x56: case 0x5A: case 0x48: break;
            default:
                this.Log(LogLevel.Error, "USB: write to a register that is not simulated: 0x{0:X}", offset);
                break;
            }
            UpdateInterrupt();
        }

        // ------------------------------------------------------------------ the bus, as a host sees it
        // D+ pulled up by a powered, running peripheral
        public bool Attached => (bcdr & DPPU) != 0 && (cntr & (PDWN | FRES)) == 0;

        // the firmware asked for a resume (CNTR.RESUME) while the bus was suspended
        public event Action RemoteWakeup;

        // a host sends nothing before its first reset, so the bus is idle and the firmware sees a suspend
        public void HostConnect() => Enter(Bus.Idle);

        public void HostDisconnect() => Enter(Bus.Off);

        // SE0 for 10 ms, then frames
        public void HostReset()
        {
            if((cntr & FRES) != 0)
            {
                return;
            }
            Wake();
            ResetState();
            framesSinceReset = 0;
            Enter(Bus.Reset);
        }

        public void HostSuspend() => Enter(Bus.Idle);

        // K for 20 ms (USB 2.0 7.1.7.7), then frames
        public void HostResume()
        {
            if(bus != Bus.Idle)
            {
                return;
            }
            Wake();
            Enter(Bus.Resume);
        }

        public TracewrightHandshake Setup(int address, int endpoint, byte[] packet)
        {
            var n = Find(address, endpoint, e => ((epr[e] >> 12) & 3) != Disabled && ((epr[e] >> 9) & 3) == TypeControl);
            if(n < 0 || (epr[n] & CTR_RX) != 0)
            {
                return TracewrightHandshake.None;      // the last packet is still unread: no answer, the host tries again
            }
            if(!Store(n, packet))
            {
                return TracewrightHandshake.None;
            }
            // the next data packet is DATA1 both ways, and both directions wait for the firmware
            epr[n] = (ushort)((epr[n] & (TYPE | KIND | EA | CTR_TX)) | CTR_RX | SETUP | DTOG_RX | DTOG_TX
                              | (Nak << 12) | (Nak << 4));
            UpdateInterrupt();
            return TracewrightHandshake.Ack;
        }

        // `data1`: the PID the device sent (true = DATA1)
        public TracewrightHandshake In(int address, int endpoint, out byte[] data, out bool data1)
        {
            data = null;
            data1 = false;
            var n = Find(address, endpoint, e => ((epr[e] >> 4) & 3) != Disabled);
            if(n < 0 || Unsupported(n))
            {
                return TracewrightHandshake.None;
            }
            var stat = (epr[n] >> 4) & 3;
            if(stat != Valid)
            {
                return stat == Stall ? TracewrightHandshake.Stall : TracewrightHandshake.Nak;
            }
            data1 = (epr[n] & DTOG_TX) != 0;
            data = Read(Table(n, 0), Table(n, 2) & 0x3FF);
            epr[n] = (ushort)((epr[n] & ~(3 << 4)) | (Nak << 4) | CTR_TX);
            epr[n] ^= DTOG_TX;
            UpdateInterrupt();
            return TracewrightHandshake.Ack;
        }

        public TracewrightHandshake Out(int address, int endpoint, byte[] data, bool data1)
        {
            var n = Find(address, endpoint, e => ((epr[e] >> 12) & 3) != Disabled);
            if(n < 0 || Unsupported(n))
            {
                return TracewrightHandshake.None;
            }
            var stat = (epr[n] >> 12) & 3;
            if(stat != Valid)
            {
                return stat == Stall ? TracewrightHandshake.Stall : TracewrightHandshake.Nak;
            }
            if(((epr[n] & DTOG_RX) != 0) != data1)
            {
                return TracewrightHandshake.Ack;       // a repeat of the last packet: acknowledged and dropped
            }
            var statusOut = ((epr[n] >> 9) & 3) == TypeControl && (epr[n] & KIND) != 0;
            if((statusOut && data.Length != 0) || !Store(n, data))
            {
                return TracewrightHandshake.Stall;
            }
            epr[n] = (ushort)((epr[n] & ~((3 << 12) | SETUP)) | (Nak << 12) | CTR_RX);
            epr[n] ^= DTOG_RX;
            UpdateInterrupt();
            return TracewrightHandshake.Ack;
        }

        public long Size => 0x400;

        public GPIO IRQ { get; }

        // ------------------------------------------------------------------ inside
        private void Enter(Bus next)
        {
            bus = next;
            phaseFrames = idleFrames = 0;
            frameTimer.Enabled = next != Bus.Off;
        }

        // Bus activity while the firmware has the peripheral in suspend mode. That WKUP needs FSUSP is from
        // memory of the reference manual: the drivers tried work with it but none shows it.
        private void Wake()
        {
            if((cntr & FSUSP) != 0)
            {
                cntr &= unchecked((ushort)~LPMODE);
                Raise(WKUP);
            }
        }

        private void Frame()
        {
            phaseFrames++;
            if((bus == Bus.Reset && phaseFrames >= 10) || (bus == Bus.Resume && phaseFrames >= 20))
            {
                Enter(Bus.Running);
            }
            if(bus == Bus.Running)
            {
                frame = (frame + 1) & 0x7FF;
                framesSinceReset++;
                Raise(SOF);
                return;
            }
            if(bus == Bus.Reset)
            {
                return;
            }
            idleFrames++;
            // the frame is missed: also counted while the firmware drives a resume, which it times with these
            if((cntr & FSUSP) == 0 || (cntr & RESUME) != 0)
            {
                Raise(ESOF);
            }
            if(bus == Bus.Idle && idleFrames == 3 && (cntr & FSUSP) == 0)
            {
                Raise(SUSP);
            }
        }

        // That a bus reset leaves the CTR bits is from memory of the reference manual: no driver tried depends on it.
        private void ResetState()
        {
            for(var i = 0; i < Endpoints; i++)
            {
                epr[i] &= CTR_RX | CTR_TX;
            }
            daddr = 0;
            Raise(RESET);
        }

        private void Raise(ushort flag)
        {
            if((cntr & (PDWN | FRES)) != 0 && flag != RESET)
            {
                return;
            }
            istr |= flag;
            UpdateInterrupt();
        }

        private void WriteEndpoint(int n, ushort value)
        {
            var old = epr[n];
            var kept = old & value & (CTR_RX | CTR_TX);                     // write 0 to clear
            var toggled = (old ^ value) & (DTOG_RX | DTOG_TX | (3 << 12) | (3 << 4));
            epr[n] = (ushort)(kept | toggled | (old & SETUP) | (value & (TYPE | KIND | EA)));
            Unsupported(n);
            UpdateInterrupt();
        }

        private bool Unsupported(int n)
        {
            var type = (epr[n] >> 9) & 3;
            var enabled = ((epr[n] >> 12) & 3) != Disabled || ((epr[n] >> 4) & 3) != Disabled;
            if(!enabled || !(type == TypeIso || (type == TypeBulk && (epr[n] & KIND) != 0)))
            {
                return false;
            }
            this.Log(LogLevel.Error, "USB: endpoint register {0} is {1}, which is not simulated", n,
                     type == TypeIso ? "isochronous" : "double-buffered");
            return true;
        }

        private int Find(int address, int endpoint, Func<int, bool> enabled)
        {
            if(!Attached || bus != Bus.Running || (daddr & EF) == 0 || (daddr & 0x7F) != address)
            {
                return -1;
            }
            for(var i = 0; i < Endpoints; i++)
            {
                if((epr[i] & EA) == endpoint && enabled(i))
                {
                    return i;
                }
            }
            return -1;
        }

        private int Table(int n, int field) => pma.ReadWord(btable + 8 * n + field);

        private byte[] Read(int address, int count)
        {
            var data = new byte[count];
            for(var i = 0; i < count; i++)
            {
                data[i] = address + i < PacketMemory ? pma.ReadByte(address + i) : (byte)0;
            }
            return data;
        }

        // false: more bytes than the buffer the firmware declared
        private bool Store(int n, byte[] data)
        {
            var count = Table(n, 6);
            var blocks = (count >> 10) & 0x1F;
            var room = (count & 0x8000) != 0 ? (blocks + 1) * 32 : blocks * 2;
            var address = Table(n, 4);
            for(var i = 0; i < Math.Min(data.Length, room) && address + i < PacketMemory; i++)
            {
                pma.WriteByte(address + i, data[i]);
            }
            if(data.Length > room)
            {
                this.Log(LogLevel.Error, "USB: {0} bytes sent to endpoint register {1}, whose buffer holds {2}",
                         data.Length, n, room);
                return false;
            }
            pma.WriteWord(btable + 8 * n + 6, (ushort)((count & 0xFC00) | data.Length));
            return true;
        }

        private ushort InterruptStatus()
        {
            for(var i = 0; i < Endpoints; i++)
            {
                if((epr[i] & (CTR_RX | CTR_TX)) != 0)
                {
                    return (ushort)(istr | CTR | ((epr[i] & CTR_RX) != 0 ? DIR : 0) | i);
                }
            }
            return istr;
        }

        private void UpdateInterrupt()
        {
            IRQ.Set((InterruptStatus() & cntr & (CTR | ISTR_FLAGS)) != 0);
        }

        private const int Endpoints = 8;
        private const int PacketMemory = 1024;
        private const int Disabled = 0, Stall = 1, Nak = 2, Valid = 3;
        private const int TypeBulk = 0, TypeControl = 1, TypeIso = 2;
        // EPnR
        private const ushort CTR_RX = 0x8000, DTOG_RX = 0x4000, SETUP = 0x0800, TYPE = 0x0600, KIND = 0x0100;
        private const ushort CTR_TX = 0x0080, DTOG_TX = 0x0040, EA = 0x000F;
        // CNTR
        private const ushort L1REQM = 0x0080, L1RESUME = 0x0020, RESUME = 0x0010, FSUSP = 0x0008;
        private const ushort LPMODE = 0x0004, PDWN = 0x0002, FRES = 0x0001;
        // ISTR (a mask bit in CNTR sits at the same place)
        private const ushort CTR = 0x8000, WKUP = 0x1000, SUSP = 0x0800, RESET = 0x0400, SOF = 0x0200, ESOF = 0x0100;
        private const ushort DIR = 0x0010, ISTR_FLAGS = 0x7F00;
        private const ushort DPPU = 0x8000, EF = 0x0080;

        private readonly ArrayMemory pma;
        private readonly LimitTimer frameTimer;
        private readonly ushort[] epr = new ushort[Endpoints];
        private ushort cntr, istr, daddr, btable, bcdr;
        private int frame, framesSinceReset, idleFrames, phaseFrames;
        private Bus bus;

        private enum Bus { Off, Idle, Reset, Resume, Running }
    }
}

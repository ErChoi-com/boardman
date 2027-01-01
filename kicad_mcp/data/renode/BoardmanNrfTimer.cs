// The timer of Nordic's nRF52 (nRF52840 Product Specification, TIMER), in place of Renode's, which has no SHORTS (a timer that clears itself at a compare, as
// Nordic's driver sets every periodic one up, fired once and never again) and no BITMODE.
//
// Count is what the running clock has counted since `zero`, in BITMODE's width; the clock is asked to call at the next count that equals a CC.
using System;
using System.Collections.Generic;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.Miscellaneous;

namespace Antmicro.Renode.Peripherals.Timers
{
    public class BoardmanNrfTimer : IDoubleWordPeripheral, IKnownSize, INRFEventProvider
    {
        public BoardmanNrfTimer(IMachine machine, int numberOfEvents)
        {
            this.machine = machine;
            compare = new uint[numberOfEvents];
            reached = new bool[numberOfEvents];
            clock = new ComparingTimer(machine.ClockSource, Hz, this, "count", eventEnabled: true);
            clock.CompareReached += Matches;
            Reset();
        }

        public GPIO IRQ { get; } = new GPIO();

        public long Size => 0x1000;

        public event Action<uint> EventTriggered;

        public void Reset()
        {
            clock.Reset();
            clock.EventEnabled = true;
            Array.Clear(compare, 0, compare.Length);
            Array.Clear(reached, 0, reached.Length);
            shorts = interrupts = mode = width = zero = counted = 0;
            prescaler = 4;
            clock.Divider = 16;
            started = false;
            IRQ.Unset();
        }

        public uint ReadDoubleWord(long offset)
        {
            var n = (int)(offset & 0x3F) / 4;
            switch(offset)
            {
            case 0x200: return (uint)shorts;
            case 0x304:
            case 0x308: return (uint)interrupts;
            case 0x504: return (uint)mode;
            case 0x508: return (uint)width;
            case 0x510: return prescaler;
            }
            return offset >= 0x140 && offset < 0x140 + 4 * compare.Length ? (reached[n] ? 1u : 0) : offset >= 0x540 && offset < 0x540 + 4 * compare.Length ? compare[n] : 0;
        }

        public void WriteDoubleWord(long offset, uint value)
        {
            var n = (int)(offset & 0x3F) / 4;
            if(machine.SystemBus.TryGetCurrentCPU(out var cpu))
            {
                cpu.SyncTime();
            }
            switch(offset)
            {
            case 0x000: if(value != 0) { started = true; } break;
            case 0x004:
            case 0x010: if(value != 0) { started = false; } break;
            case 0x008: if(value != 0 && started && mode != 0) { Count(); } return;
            case 0x00C: if(value != 0) { Clear(); } break;
            case 0x200: shorts = value; return;
            case 0x304: interrupts |= value; Tell(); return;
            case 0x308: interrupts &= ~value; Tell(); return;
            case 0x504: mode = value & 3; break;
            case 0x508: width = value & 3; break;
            case 0x510:
                var now = Now;
                prescaler = value & 15;
                clock.Divider = 1UL << (int)prescaler;
                zero = clock.Value - now;
                break;
            default:
                if(offset >= 0x40 && offset < 0x40 + 4 * compare.Length)
                {
                    if(value != 0) { compare[n] = (uint)Now; }
                }
                else if(offset >= 0x140 && offset < 0x140 + 4 * compare.Length)
                {
                    reached[n] = value != 0;
                    Tell();
                    return;
                }
                else if(offset >= 0x540 && offset < 0x540 + 4 * compare.Length)
                {
                    compare[n] = value;
                }
                else
                {
                    return;
                }
                break;
            }
            Plan();
        }

        private ulong Period => 1UL << new[] { 16, 8, 24, 32 }[width];

        private ulong Now => (mode == 0 ? clock.Value - zero : counted) & (Period - 1);

        private void Clear()
        {
            zero = clock.Value;
            counted = 0;
        }

        private void Count()
        {
            counted++;
            Matches();
        }

        private void Plan()
        {
            clock.Enabled = started && mode == 0;
            if(clock.Enabled)
            {
                var now = Now;
                clock.Compare = clock.Value + compare.Select(c => (c - now - 1 & Period - 1) + 1).Min();
            }
        }

        private void Matches()
        {
            var now = Now;
            var mine = Enumerable.Range(0, compare.Length).Where(i => (compare[i] & Period - 1) == now).ToList();
            foreach(var i in mine)
            {
                reached[i] = true;
                if((shorts >> i & 1) != 0) { Clear(); }
                if((shorts >> i + 8 & 1) != 0) { started = false; }
            }
            Plan();
            Tell();
            foreach(var i in mine)
            {
                EventTriggered?.Invoke(0x140u + 4 * (uint)i);
            }
        }

        private void Tell() => IRQ.Set(Enumerable.Range(0, compare.Length).Any(i => reached[i] && (interrupts >> 16 + i & 1) != 0));

        private ulong shorts, interrupts, mode, width, zero, counted;
        private uint prescaler;
        private bool started;

        private readonly uint[] compare;
        private readonly bool[] reached;
        private readonly ComparingTimer clock;
        private readonly IMachine machine;
        private const ulong Hz = 16000000;
    }
}

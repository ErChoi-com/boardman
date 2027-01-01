// A program that waits by asking a register of the bus over and over (ST's LL_mDelay reads SysTick's COUNTFLAG) makes Renode call the
// register's model each time, thousands of times slower than the program itself. Nothing can change before the next event of the machine's
// clock, so when a loop has asked the same question with the same answer four times, in the same state, the processor goes on just before it.
//
// "The same state": the loop is short, calls nothing, its registers and the top of its stack are as the last time round, and it stores nowhere
// but on the stack. A loop that counts how often it asks is none.
using System;
using System.Collections.Generic;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class BoardmanPolls : IPeripheral
    {
        public BoardmanPolls(IMachine machine, IBusPeripheral of, CortexM cpu, int register)
        {
            this.machine = machine;
            this.cpu = cpu;
            machine.StateChanged += (_, state) =>       // the peripheral is on the bus once the whole platform file is loaded
            {
                if(hooked || state.CurrentState != MachineStateChangedEventArgs.State.Started)
                {
                    return;
                }
                hooked = true;
                machine.SystemBus.SetHookAfterPeripheralRead<uint>(of, (value, offset) =>
                {
                    if(offset == register) Asked(value);
                    return value;
                });
            };
        }

        public void Reset()
        {
            same = 0;
        }

        // How much of the time was skipped, in microseconds.
        public ulong Skipped { get; private set; }

        private void Asked(uint value)
        {
            if(!machine.SystemBus.TryGetCurrentCPU(out var by) || by != cpu)
            {
                return;
            }
            uint pc = cpu.PC;
            same = pc == at && value == answer ? same + 1 : 0;
            at = pc;
            answer = value;
            if(same < 2 || !Waits(pc))
            {
                return;
            }
            cpu.SyncTime();
            var count = cpu.ExecutedInstructions;
            var now = State();
            var still = same > 2 && count - asked <= Longest && now.SequenceEqual(state);
            state = now;
            asked = count;
            if(!still)
            {
                return;
            }
            same = 0;
            var left = Math.Min((long)((BaseClockSource)machine.ClockSource).NearestLimitIn.Ticks, (long)machine.LocalTimeSource.NearestSyncPoint.Ticks - (long)machine.ElapsedVirtualTime.TimeElapsed.Ticks);
            var whole = left / (long)TimeInterval.TicksPerMicrosecond;
            if(whole < 3)
            {
                return;
            }
            Skipped += (ulong)whole - 2;
            cpu.SkipTime(TimeInterval.FromMicroseconds((ulong)whole - 2));
            cpu.RequestReturn();
        }

        private uint[] State()
        {
            var sp = (uint)cpu.SP;
            return Enumerable.Range(0, 15).Select(i => (uint)cpu.GetRegister(i)).Concat(Enumerable.Range(0, 8).Select(i =>
                machine.SystemBus.ReadDoubleWord(sp + 4 * (uint)i))).ToArray();
        }

        // Whether the instructions from here to the first jump back, over this place, are such a loop.
        private bool Waits(uint pc)
        {
            if(known.TryGetValue(pc, out var waits))
            {
                return waits;
            }
            var bus = machine.SystemBus;
            uint here = pc, back = 0;
            for(var i = 0; i < Longest && back == 0; i++)
            {
                uint code = bus.ReadWord(here);
                if(code >> 11 >= 0x1D)                          // 32 bits: a wait has no use for a store, a call or a jump of that kind
                {
                    uint second = bus.ReadWord(here + 2);
                    if((code & 0xFF10) == 0xF800 || (code & 0xFE50) == 0xE840 || (code & 0xFE50) == 0xE800 || (code & 0xF800) == 0xF000 && second >> 15 == 1)
                    {
                        break;
                    }
                    here += 4;
                    continue;
                }
                if(Stores(code) || code >> 8 == 0x47 || code >> 8 == 0xBD || (code & 0xFF00) == 0xBE00 || code >> 8 == 0xDF)
                {
                    break;
                }
                long target = code >> 12 == 0xD ? here + 4 + 2 * (sbyte)(code & 0xFF) : code >> 11 == 0x1C ? here + 4 + 2 * ((int)(code << 21) >> 21)
                    : long.MaxValue;
                if(target <= pc)
                {
                    back = (uint)target;
                }
                else if(code >> 11 == 0x1C)
                {
                    here = (uint)target;
                    continue;
                }
                here += 2;
            }
            waits = back != 0 && pc - back < 2 * Longest;
            for(var i = back; waits && i < pc; i += 2)          // what the loop does before it asks
            {
                uint code = bus.ReadWord(i);
                waits = code >> 11 < 0x1D && !Stores(code) && code >> 12 != 0xD && code >> 11 != 0x1C && code >> 8 != 0x47;
            }
            return known[pc] = waits;
        }

        // A 16-bit instruction that stores anywhere but relative to SP or R7, the frame of a program compiled without optimization.
        private static bool Stores(uint code)
        {
            switch(code >> 11)
            {
            case 0x0A:                                          // by a register: STR, STRH, STRB, LDRSB; the others of 0x0B load
                return (code >> 9 & 3) != 3;
            case 0x0C:
            case 0x0E:
            case 0x10:                                          // STR, STRB, STRH by a number
                return (code >> 3 & 7) != 7;
            case 0x18:                                          // STM
                return true;
            default:
                return code >> 9 == 0x5A;                       // PUSH
            }
        }

        private readonly Dictionary<uint, bool> known = new Dictionary<uint, bool>();
        private readonly IMachine machine;
        private readonly CortexM cpu;
        private uint at, answer;
        private uint[] state = new uint[0];
        private ulong asked;
        private int same;
        private bool hooked;

        private const int Longest = 24;
    }
}

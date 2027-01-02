//
// QSPI of Nordic's nRF52840.
//
using System;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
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
}

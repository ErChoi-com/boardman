//
// What the serial functions of Nordic's chips share, two or three of them on one address. Product specification nRF52840 v1.11, chapters TWIM and SPIM.
// Every byte takes its time on the wire at the chosen rate. What hangs on a bus is a Renode model (II2CPeripheral, ISPIPeripheral), attached as to any other controller.
//
using System;
using System.Linq;

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public abstract class NrfSerialFunction : INrfFunction
    {
        protected NrfSerialFunction(IMachine machine, IPeripheral owner, string data, string block, GPIO irq)
        {
            this.machine = machine;
            regs = new NrfRegs(machine, owner, data, block, new[] { irq }, false);
            chip = regs.Chip;
        }

        public virtual void Enable(bool on)
        {
            run++;
            enabled = on;
        }

        // EasyDMA: where the next transfer is, taken when it starts; in list mode the pointer moves on by itself
        protected (uint At, int Count) Latch(string dir)
        {
            var p = regs.Reg($"{dir}.PTR");
            var t = (p.Value, (int)regs.Reg($"{dir}.MAXCNT").Value);
            if(regs.Reg($"{dir}.LIST").Value != 0)
            {
                p.Value += (uint)t.Item2;
            }
            return t;
        }

        protected void Later(ulong ps, Action act)
        {
            var mine = run;
            regs.After(ps, () =>
            {
                if(mine == run)
                {
                    act();
                }
            });
        }

        protected double Rate(string name) => Rate(regs.Reg(name).Value);

        // FREQUENCY and BAUDRATE: the 16 MHz clock divided by the whole part of 2^32 / register. So 0x01D60000 gives 115108 baud and 0x06400000 400 kHz, as the manual's tables say.
        public static double Rate(uint register) => 16e6 / (4294967296UL / Math.Max(register, 1u));

        public NrfRegs Registers => regs;

        protected int run;
        protected bool enabled;
        protected readonly NrfRegs regs;
        protected readonly NrfChip chip;
        protected readonly IMachine machine;
    }
}

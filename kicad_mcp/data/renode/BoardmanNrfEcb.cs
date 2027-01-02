//
// ECB of Nordic's nRF51 and nRF52 chips: one block of AES from and to memory.
//
using System;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class BoardmanNrfEcb : NrfBlock
    {
        public BoardmanNrfEcb(IMachine machine, string data, string block = "ECB") : base(machine, data, block)
        {
            regs.On("STARTECB", () =>
            {
                if(busy)
                {
                    regs.Event("ERRORECB");
                    return;
                }
                busy = true;
                var mine = ++run;
                regs.After(regs.OptionPs("us", 7.2), () =>
                {
                    if(mine != run)
                    {
                        return;
                    }
                    var at = regs.Reg("ECBDATAPTR").Value;
                    var d = machine.SystemBus.ReadBytes(at, 32);
                    machine.SystemBus.WriteBytes(NrfAes.Block(d.Take(16).ToArray(), d.Skip(16).ToArray()), at + 32);
                    busy = false;
                    regs.Event("ENDECB");
                });
            });
            regs.On("STOPECB", () =>
            {
                if(busy)
                {
                    busy = false;
                    run++;
                    regs.Event("ERRORECB");
                }
            });
        }

        public override void Reset()
        {
            base.Reset();
            busy = false;
            run++;
        }

        private bool busy;
        private int run;
    }
}

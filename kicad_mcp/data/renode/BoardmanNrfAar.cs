//
// AAR of Nordic's nRF51 and nRF52 chips: finds out whose private address one is.
//
using System;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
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
                regs.After(regs.OptionPs("start_us", 1) + regs.OptionPs("key_us", 6) * (ulong)(hit < 0 ? n : hit + 1), () =>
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

//
// ECB of Nordic's nRF54L chips.
//
using System;
using System.Linq;

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class BoardmanNrf54Ecb : NrfBlock
    {
        public BoardmanNrf54Ecb(IMachine machine, string data, string block) : base(machine, data, block)
        {
            regs.On("START", () =>
            {
                if(busy)
                {
                    Abort();
                    return;
                }
                busy = true;
                regs.Reg("ERRORSTATUS").Value = 0;
                var mine = ++run;
                NrfJobs.Soon(regs, () =>
                {
                    if(mine != run)
                    {
                        return;
                    }
                    var key = NrfCipher.Backwards(regs, "KEY.VALUE", 16);
                    var from = new NrfJobs(machine, regs.Reg("IN.PTR").Value);
                    var to = new NrfJobs(machine, regs.Reg("OUT.PTR").Value);
                    var error = 0u;
                    var blocks = 0;
                    for(var first = true; ; first = false)
                    {
                        var b = from.Take(16);
                        if(b == null)
                        {
                            error = first ? 1u : 0;              // PrematureInptrEnd
                            break;
                        }
                        blocks++;
                        if(!to.Write(NrfAes.Block(key, b), false))
                        {
                            error = 2;
                            break;
                        }
                    }
                    regs.After(regs.OptionPs("block_us", 0.5) * (ulong)Math.Max(1, blocks), () =>
                    {
                        if(mine == run)
                        {
                            busy = false;
                            regs.Reg("ERRORSTATUS").Value = error;
                            regs.Event(error == 0 ? "END" : "ERROR");
                        }
                    });
                });
            });
            regs.On("STOP", () =>
            {
                if(busy)
                {
                    Abort();
                }
            }, 1);
        }

        public override void Reset()
        {
            base.Reset();
            busy = false;
        }

        private void Abort()
        {
            run++;
            busy = false;
            regs.Reg("ERRORSTATUS").Value = 3;
            regs.Event("ERROR");
        }

        private bool busy;
        private int run;
    }
}

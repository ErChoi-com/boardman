//
// AAR of Nordic's nRF54L chips.
//
using System;
using System.Linq;

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public sealed class Nrf54Aar : NrfFunction
    {
        public Nrf54Aar(IMachine machine, string data, string block) : base(machine, data, block)
        {
            regs.On("START", () =>
            {
                if(busy)
                {
                    return;
                }
                var mine = ++run;
                busy = true;
                NrfJobs.Soon(regs, () =>
                {
                    if(mine != run)
                    {
                        return;
                    }
                    var error = Work(out var keys);
                    regs.Reg("ERRORSTATUS").Value = error;
                    regs.After((ulong)((regs.Option("start_us", 0.3) + keys * regs.Option("key_us", 0.3)) * NrfChip.Us), () =>
                    {
                        if(mine != run)
                        {
                            return;
                        }
                        busy = false;
                        if(error != 0)
                        {
                            regs.Event("ERROR");
                            return;
                        }
                        regs.Event(regs.Reg("OUT.AMOUNT").Value > 0 ? "RESOLVED" : "NOTRESOLVED");
                        regs.Event("END");
                    });
                });
            });
            regs.On("STOP", () =>
            {
                run++;
                if(busy)
                {
                    busy = false;
                    regs.Event("ERROR");
                }
            }, 1);
        }

        public override void Enable(bool on)
        {
            run++;
            busy = false;
        }

        private uint Work(out int keys)
        {
            keys = 0;
            regs.Reg("OUT.AMOUNT").Value = 0;
            var from = new NrfJobs(machine, regs.Reg("IN.PTR").Value);
            var to = new NrfJobs(machine, regs.Reg("OUT.PTR").Value);
            var hash = from.Field(3);
            var random = hash == null ? null : from.Field(3);
            if(random == null)
            {
                return 1;
            }
            var block = new byte[16];
            for(var i = 0; i < 3; i++)
            {
                block[15 - i] = random[i];
            }
            for(var found = 0u; found < regs.Reg("MAXRESOLVED").Value; keys++)
            {
                var key = from.Take(16);
                if(key == null)
                {
                    break;
                }
                var h = NrfAes.Block(key, block);
                if(h[15] == hash[0] && h[14] == hash[1] && h[13] == hash[2])
                {
                    found++;
                    regs.Reg("OUT.AMOUNT").Value = 2 * found;
                    if(!to.Write(new[] { (byte)keys, (byte)(keys >> 8) }, false))
                    {
                        return 2;
                    }
                }
            }
            return 0;
        }

        private bool busy;
        private int run;
    }
}

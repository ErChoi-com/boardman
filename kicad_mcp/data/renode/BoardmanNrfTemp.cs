//
// TEMP of Nordic's chips.
//
using System;

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class BoardmanNrfTemp : NrfBlock
    {
        public BoardmanNrfTemp(IMachine machine, string data, string block = "TEMP") : base(machine, data, block)
        {
            Temperature = regs.Option("celsius", 25);
            regs.On("START", () =>
            {
                var mine = ++run;
                regs.After(regs.OptionPs("us", 36), () =>
                {
                    if(mine == run)
                    {
                        regs.Reg("TEMP").Value = (uint)(int)Math.Round(Temperature * 4);
                        regs.Event("DATARDY");
                    }
                });
            });
            regs.On("STOP", () => run++, 1);
        }

        public double Temperature { get; set; }
        private int run;
    }
}

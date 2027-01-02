//
// RNG of Nordic's chips.
//
using System;

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class BoardmanNrfRng : NrfBlock
    {
        // The same seed gives the same numbers, so that a run can be repeated. They aren't random. Without a seed the first chip gets 1, the next 2 and so on: two
        // chips with the same numbers would give themselves the same address.
        public BoardmanNrfRng(IMachine machine, string data, string block = "RNG", int seed = 0) : base(machine, data, block)
        {
            this.seed = seed = seed == 0 ? ++made : seed;
            random = new Random(seed);
            regs.On("START", () =>
            {
                if(!running)
                {
                    running = true;
                    Next(regs.OptionPs("start_us", 128), ++run);
                }
            });
            regs.On("STOP", () =>
            {
                running = false;
                run++;
            }, 1);
        }

        public override void Reset()
        {
            base.Reset();
            running = false;
            run++;
        }

        private void Next(ulong first, int mine)
        {
            regs.After(first + (regs.Field("CONFIG", "DERCEN").On ? regs.OptionPs("corrected_us", 120) : regs.OptionPs("raw_us", 30)), () =>
            {
                if(mine != run)
                {
                    return;
                }
                regs.Reg("VALUE").Value = (uint)random.Next(256);
                regs.Event("VALRDY");
                if(mine == run)
                {
                    Next(0, mine);
                }
            });
        }

        public int Seed
        {
            get => seed;
            set => random = new Random(seed = value);
        }

        private int seed, run;
        private bool running;
        private Random random;
        private static int made;
    }
}

// Counts a step every step_us from START on, says FULL at the number in LIMIT and starts again. An example of a block of one's own: docs/chip-configs.md.
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class StepCounter : NrfBlock             // boardman's: registers, tasks, events, shortcuts, interrupt and links by the names in the config
    {
        public StepCounter(IMachine machine, string data, string block) : base(machine, data, block)
        {
            regs.On("START", () => Next(++run));
            regs.On("STOP", () => run++);
            regs.On("CLEAR", () => regs.Reg("COUNT").Value = 0);
        }

        private void Next(int mine)
        {
            regs.After(regs.OptionPs("step_us", 10), () =>
            {
                if(mine != run)
                {
                    return;                         // stopped or started again since
                }
                if(++regs.Reg("COUNT").Value >= regs.Reg("LIMIT").Value)
                {
                    regs.Event("FULL");
                }
                Next(mine);
            });
        }

        private int run;
    }
}

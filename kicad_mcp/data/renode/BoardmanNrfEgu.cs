//
// EGU of Nordic's chips: events that the program raises itself.
//
using System;
using System.Linq;

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class BoardmanNrfEgu : NrfBlock
    {
        public BoardmanNrfEgu(IMachine machine, string data, string block) : base(machine, data, block)
        {
            foreach(var t in regs.Tasks.Keys.Where(t => t.StartsWith("TRIGGER")))
            {
                var ev = "TRIGGERED" + t.Substring(7);
                regs.On(t, () => regs.Event(ev));
            }
        }
    }
}

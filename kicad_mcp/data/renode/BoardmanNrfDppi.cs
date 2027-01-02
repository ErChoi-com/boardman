//
// Event links of Nordic's nRF53 and nRF54L chips: numbered channels (DPPI), with bridges between the chip's parts (PPIB).
//
using System;
using System.Collections.Generic;
using System.Linq;

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // One controller for each part of the chip. A task or event of a block is put on a channel by the block's own SUBSCRIBE and PUBLISH registers.
    public class BoardmanNrfDppi : NrfBlock, INrfLink
    {
        public BoardmanNrfDppi(IMachine machine, string data, string block) : base(machine, data, block)
        {
            region = NrfChip.Region(regs.Base);
            chip.Domains[region] = this;
            chen = regs.Reg("CHEN");
            regs.Reg("CHENSET").OnRead = regs.Reg("CHENCLR").OnRead = () => chen.Value;
            regs.Reg("CHENSET").OnWrite = (_, v) => chen.Value |= v;
            regs.Reg("CHENCLR").OnWrite = (_, v) => chen.Value &= ~v;
            for(var g = 0; regs.Has($"CHG{g}.EN"); g++)
            {
                var members = regs.Reg($"CHG{g}");
                regs.On($"CHG{g}.EN", () => chen.Value |= members.Value, 1);
                regs.On($"CHG{g}.DIS", () => chen.Value &= ~members.Value);
            }
        }

        public void Event(uint channel)
        {
            if((chen.Value >> (int)channel & 1) == 0)
            {
                return;
            }
            var at = chip.NextEdge;
            var first = !waiting.TryGetValue(at, out var list);
            if(first)
            {
                waiting[at] = list = new List<(NrfRegs, NrfTask)>();
            }
            foreach(var l in chip.Listeners(region, channel))
            {
                if(!list.Contains(l))
                {
                    list.Add(l);
                }
            }
            if(first)
            {
                regs.At(at, () =>
                {
                    waiting.Remove(at);
                    foreach(var (block, task) in list.OrderBy(t => t.Item2.Order))
                    {
                        block.Do(task);
                    }
                });
            }
        }

        public override void Reset()
        {
            base.Reset();
            waiting.Clear();
        }

        private readonly uint region;
        private readonly NrfReg chen;
        private readonly Dictionary<ulong, List<(NrfRegs, NrfTask)>> waiting = new Dictionary<ulong, List<(NrfRegs, NrfTask)>>();
    }

    // What one end is told to send, the other end receives, channel by channel.
    public class BoardmanNrfPpib : NrfBlock
    {
        public BoardmanNrfPpib(IMachine machine, string data, string block) : base(machine, data, block)
        {
            chip.Bridges[block] = regs;
            var other = (string)regs.Options["other_end"];
            for(var i = 0; regs.Has($"SEND{i}"); i++)
            {
                var n = i;
                regs.On($"SEND{i}", () =>
                {
                    if(chip.Bridges.TryGetValue(other, out var far))
                    {
                        far.Event($"RECEIVE{n}");
                    }
                });
            }
        }
    }
}

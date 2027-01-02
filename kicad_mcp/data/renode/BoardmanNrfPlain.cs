//
// Registers of Nordic's nRF54L chips that hold what is written and do nothing in the simulation: access rules, trims, supply settings.
//
using System;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CPU;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // Registers that hold what is written and do nothing in the simulation: access rules, trims, supply settings.
    public class BoardmanNrfPlain : NrfBlock
    {
        public BoardmanNrfPlain(IMachine machine, string data, string block) : base(machine, data, block)
        {
            foreach(var t in regs.Tasks.Keys)
            {
                regs.On(t, () => { });
            }
            foreach(var m in (regs.Options["follows"] as Newtonsoft.Json.Linq.JObject)?.Properties() ?? Enumerable.Empty<Newtonsoft.Json.Linq.JProperty>())
            {
                var source = regs.Reg((string)m.Value);
                regs.Reg(m.Name).OnRead = () => source.Value;
            }
            foreach(var m in (regs.Options["reads"] as Newtonsoft.Json.Linq.JObject)?.Properties() ?? Enumerable.Empty<Newtonsoft.Json.Linq.JProperty>())
            {
                var value = (uint)m.Value;
                regs.Reg(m.Name).OnRead = () => value;
            }
            if((string)regs.Options["off"] is string off)
            {
                regs.Reg(off).OnWrite = (_, v) =>
                {
                    if((v & 1) != 0)
                    {
                        this.Log(LogLevel.Warning, "System OFF isn't modelled on this chip: the processor stops for good");
                        foreach(var cpu in machine.SystemBus.GetCPUs().OfType<TranslationCPU>())
                        {
                            cpu.IsHalted = true;
                        }
                    }
                };
            }
        }
    }
}

//
// Event links of Nordic's nRF51 and nRF52 chips (PPI): an event of one block starts a task of another without the processor.
//
using System;
using System.Collections.Generic;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;
using Newtonsoft.Json.Linq;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class BoardmanNrfPpi : NrfBlock, INrfLink
    {
        public BoardmanNrfPpi(IMachine machine, string data, string block = "PPI") : base(machine, data, block)
        {
            chip.Link = this;
            chen = regs.Reg("CHEN");
            regs.Reg("CHENSET").OnRead = regs.Reg("CHENCLR").OnRead = () => chen.Value;
            regs.Reg("CHENSET").OnWrite = (_, v) => chen.Value |= v;
            regs.Reg("CHENCLR").OnWrite = (_, v) => chen.Value &= ~v;
            var all = new List<Channel>();
            for(var i = 0; regs.Has($"CH{i}.EEP"); i++)
            {
                all.Add(new Channel { Number = i, Event = regs.Reg($"CH{i}.EEP"), Task = regs.Reg($"CH{i}.TEP"), Fork = regs.Reg($"FORK{i}.TEP") });
            }
            foreach(var f in (regs.Options["fixed"] as JObject)?.Properties() ?? Enumerable.Empty<JProperty>())
            {
                var n = int.Parse(f.Name);
                all.Add(new Channel { Number = n, Event = Fixed((string)f.Value[0]), Task = Fixed((string)f.Value[1]), Fork = regs.Reg($"FORK{n}.TEP") });
            }
            channels = all.ToArray();
            foreach(var c in channels)
            {
                c.Event.OnWrite = (_, v) => Foreign(v);
            }
            for(var g = 0; regs.Has($"CHG{g}.EN"); g++)
            {
                var members = regs.Reg($"CHG{g}");
                regs.On($"CHG{g}.EN", () => chen.Value |= members.Value, 1);            // in one instant with DIS of the same channel, EN wins
                regs.On($"CHG{g}.DIS", () => chen.Value &= ~members.Value);
            }
        }

        private NrfReg Fixed(string name)       // "TIMER0.COMPARE0"
        {
            var dot = name.IndexOf('.');
            var b = chip.Data["blocks"][name.Substring(0, dot)];
            var what = name.Substring(dot + 1);
            return new NrfReg { Value = (uint)b["base"] + (uint)(b["events"][what] ?? b["tasks"][what]) };
        }

        // a class of Renode's own, on an address that no block of ours has, can be an event's source too
        private void Foreign(uint address)
        {
            var at = address & ~0xFFFu;
            if(address != 0 && !chip.Has(at) && foreign.Add(at) && chip.Machine.SystemBus.WhatPeripheralIsAt(address) is INRFEventProvider other)
            {
                other.EventTriggered += offset => Event(at + offset);
            }
        }

        public override void Reset()
        {
            base.Reset();
            waiting.Clear();
        }

        public void Event(uint address)
        {
            if(chen.Value == 0)
            {
                return;
            }
            foreach(var c in channels)
            {
                if(c.Event.Value == address && (chen.Value >> c.Number & 1) != 0)
                {
                    Later(c.Task.Value);
                    if(c.Fork.Value != 0)
                    {
                        Later(c.Fork.Value);
                    }
                }
            }
        }

        private void Later(uint task)
        {
            if(task == 0)
            {
                return;
            }
            var at = chip.NextEdge;
            if(!waiting.TryGetValue(at, out var list))
            {
                waiting[at] = list = new List<uint>();
                regs.At(at, () =>
                {
                    waiting.Remove(at);
                    foreach(var t in list.Distinct().OrderBy(chip.OrderOf))      // two events that meet give a task once
                    {
                        chip.RunTask(t);
                    }
                });
            }
            list.Add(task);
        }

        private readonly HashSet<uint> foreign = new HashSet<uint>();
        private readonly NrfReg chen;
        private readonly Channel[] channels;
        private readonly Dictionary<ulong, List<uint>> waiting = new Dictionary<ulong, List<uint>>();

        private struct Channel
        {
            public int Number;
            public NrfReg Event, Task, Fork;
        }
    }
}

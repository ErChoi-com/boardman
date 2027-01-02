//
// GPIOTE of Nordic's chips: pins that raise events and events that move pins. Product specification nRF52840 v1.11, chapter GPIOTE.
//
using System;
using System.Linq;

using Antmicro.Renode.Core;
using Newtonsoft.Json.Linq;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class BoardmanNrfGpiote : NrfBlock
    {
        public BoardmanNrfGpiote(IMachine machine, string data, string block = "GPIOTE") : base(machine, data, block)
        {
            pins = NrfPins.Of(chip);
            n = Enumerable.Range(0, 64).TakeWhile(i => regs.Has($"CONFIG{i}")).Count();
            held = Enumerable.Repeat(-1, n).ToArray();
            level = new bool[n];
            before = new bool[n];
            tasks = new bool[n];
            since = new ulong[n];
            for(var i = 0; i < n; i++)
            {
                var j = i;
                regs.Reg($"CONFIG{i}").OnWrite = (_, __) => Configure(j);
                // several tasks of one channel at once: OUT wins over CLR, CLR over SET, so they run in the other order
                regs.On($"SET{i}", () => Put(j, true), 0);
                regs.On($"CLR{i}", () => Put(j, false), 1);
                regs.On($"OUT{i}", () =>
                {
                    var how = Of(j, "POLARITY");
                    var was = since[j] == chip.Now ? before[j] : level[j];
                    Put(j, how == 0 ? was : how == 1 || (how == 3 && !was));
                }, 2);
            }
            pins.Changed += (pin, now) =>
            {
                for(var i = 0; i < n; i++)
                {
                    var how = Of(i, "POLARITY");
                    if(Of(i, "MODE") == 1 && Pin(i) == pin && (how == 3 || (how == 1 && now) || (how == 2 && !now)))
                    {
                        regs.Event($"IN{i}");
                    }
                }
            };
            var ports = (regs.Options["ports"] as JArray)?.Select(p => (int)p).ToArray();      // null: all of them
            pins.Detected += port =>
            {
                if(ports != null && !ports.Contains(port))
                {
                    return;
                }
                if(chip.WakeUp != null)
                {
                    chip.WakeUp();
                }
                else
                {
                    regs.Event("PORT");
                }
            };
        }

        public override void Reset()
        {
            base.Reset();
            for(var i = 0; i < n; i++)
            {
                Configure(i);
            }
        }

        private void Configure(int i)
        {
            var mode = Of(i, "MODE");
            var pin = mode == 1 || mode == 3 ? Pin(i) : -1;
            if(held[i] >= 0 && held[i] != pin)
            {
                pins.Release(held[i], regs.Reg($"CONFIG{i}"));
            }
            if(mode == 1)
            {
                pins.Take(pin, regs.Reg($"CONFIG{i}"), null);
            }
            else if(pin >= 0 && (held[i] != pin || tasks[i] != (mode == 3)))
            {
                level[i] = Of(i, "OUTINIT") != 0;
                pins.Take(pin, regs.Reg($"CONFIG{i}"), level[i]);
            }
            held[i] = pin;
            tasks[i] = mode == 3;
        }

        private void Put(int i, bool to)
        {
            if(held[i] >= 0 && tasks[i])
            {
                if(since[i] != chip.Now)
                {
                    since[i] = chip.Now;
                    before[i] = level[i];
                }
                level[i] = to;
                pins.Drive(held[i], regs.Reg($"CONFIG{i}"), to);
            }
        }

        private int Pin(int i) => (int)(Of(i, "PSEL") + 32 * Of(i, "PORT"));

        private uint Of(int i, string field) => regs.Reg($"CONFIG{i}").Fields.TryGetValue(field, out var f) ? f.Value : 0;

        private readonly int n;
        private readonly int[] held;
        private readonly bool[] level, before, tasks;
        private readonly ulong[] since;
        private readonly NrfPins pins;
    }
}

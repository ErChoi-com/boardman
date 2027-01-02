//
// TIMER of Nordic's chips.
//
using System;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class BoardmanNrfTimer : NrfBlock
    {
        public BoardmanNrfTimer(IMachine machine, string data, string block) : base(machine, data, block)
        {
            n = (int)regs.Option("cc", 4);
            mhz = regs.Option("mhz", 16);
            cc = Enumerable.Range(0, n).Select(i => regs.Reg($"CC{i}")).ToArray();
            prescaler = regs.Field("PRESCALER", "PRESCALER");
            bitmode = regs.Field("BITMODE", "BITMODE");
            mode = regs.Field("MODE", "MODE");
            regs.On("START", () =>
            {
                if(!running)
                {
                    running = true;
                    from = chip.Now;
                    Plan();
                }
            });
            regs.On("STOP", () => Freeze(false), 1);
            regs.On("SHUTDOWN", () => Freeze(false), 1);
            regs.On("CLEAR", () =>
            {
                held = 0;
                from = chip.Now;
                Plan();
            }, 1);
            regs.On("COUNT", () =>
            {
                if(mode.Value != 0 && running)
                {
                    held = (held + 1) & Top;
                    Hit((uint)held);
                }
            });
            for(var i = 0; i < n; i++)
            {
                var j = i;
                regs.On($"CAPTURE{i}", () =>
                {
                    cc[j].Value = Count;
                    Plan();
                });
                cc[i].OnWrite = (_, __) => Plan();
            }
            regs.Reg("BITMODE").OnWrite = regs.Reg("PRESCALER").OnWrite = regs.Reg("MODE").OnWrite = (old, now) =>
            {
                if(running && old != now)
                {
                    this.Log(LogLevel.Warning, "{0}: BITMODE, PRESCALER and MODE may be changed only while the timer is stopped", regs.Name);
                }
                Plan();
            };
        }

        public override void Reset()
        {
            base.Reset();
            running = false;
            held = 0;
            plan = null;
        }

        public uint Count => (uint)((running && mode.Value == 0 ? held + (chip.Now - from) / Step : held) & Top);

        private void Freeze(bool clear)
        {
            held = clear ? 0 : Count;
            running = false;
            Plan();
        }

        private void Plan()
        {
            chip.Cancel(plan);
            plan = null;
            if(!running || mode.Value != 0)
            {
                return;
            }
            var passed = (chip.Now - from) / Step;
            var count = (held + passed) & Top;
            var best = ulong.MaxValue;
            foreach(var c in cc)
            {
                var d = (c.Value - count) & Top;           // a count that stands at CC already comes round once more
                best = Math.Min(best, d == 0 ? Top + 1 : d);
            }
            plan = regs.At(from + (passed + best) * Step, () =>
            {
                plan = null;
                var at = (uint)Count;
                Hit(at);
                if(plan == null)
                {
                    Plan();
                }
            });
        }

        private void Hit(uint count)
        {
            for(var i = 0; i < n; i++)
            {
                if((cc[i].Value & Top) == count)
                {
                    regs.Event($"COMPARE{i}");
                }
            }
        }

        private ulong Top => bitmode.Value == 0 ? 0xFFFFu : bitmode.Value == 1 ? 0xFFu : bitmode.Value == 2 ? 0xFFFFFFu : 0xFFFFFFFFu;
        private ulong Step => (ulong)(1000000 / mhz) << (int)Math.Min(prescaler.Value, 9);

        private bool running;
        private ulong held, from;
        private NrfEvent plan;
        private readonly int n;
        private readonly double mhz;
        private readonly NrfReg[] cc;
        private readonly NrfField prescaler, bitmode, mode;
    }
}

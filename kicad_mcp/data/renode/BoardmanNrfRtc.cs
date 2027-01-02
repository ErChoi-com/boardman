//
// RTC of Nordic's nRF51, nRF52 and nRF53 chips: a counter on the 32.768 kHz clock.
//
using System;
using System.Collections.Generic;
using System.Linq;

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // Counts edges of the 32768 Hz clock. A task acts at the first edge at least half a period away, so 15 to 46 us later. A compare value has to be at least two ahead
    // of the counter when it is written; one ahead may or may not fire on the chip, here it doesn't.
    public class BoardmanNrfRtc : NrfBlock
    {
        public BoardmanNrfRtc(IMachine machine, string data, string block) : base(machine, data, block)
        {
            n = (int)regs.Option("cc", 4);
            cc = Enumerable.Range(0, n).Select(i => regs.Reg($"CC{i}")).ToArray();
            tooLate = new ulong[n];
            evten = regs.Reg("EVTEN");
            regs.Reg("EVTENSET").OnRead = regs.Reg("EVTENCLR").OnRead = () => evten.Value;
            regs.Reg("EVTENSET").OnWrite = (_, v) => { evten.Value |= v; Plan(); };
            regs.Reg("EVTENCLR").OnWrite = (_, v) => { evten.Value &= ~v; Plan(); };
            evten.OnWrite = (_, __) => Plan();
            regs.EnablesChanged = Plan;
            regs.Reg("COUNTER").OnRead = () => Counter;
            var prescaler = regs.Reg("PRESCALER");
            prescaler.OnWrite = (old, _) =>
            {
                if(running)
                {
                    prescaler.Value = old;          // no effect while it runs
                }
            };
            regs.On("START", () => Later(() =>
            {
                if(!running)
                {
                    running = true;
                    period = regs.Reg("PRESCALER").Value + 1;
                    zero = Edge(chip.Now) - 1;
                    if(period == 1)
                    {
                        Hit();
                    }
                }
            }));
            regs.On("STOP", () => Later(() =>
            {
                held = Counter;
                running = false;
            }), 1);
            regs.On("CLEAR", () => Later(() => Set(0)));
            regs.On("TRIGOVRFLW", () => Later(() => Set(0xFFFFF0)));
            for(var i = 0; i < n; i++)
            {
                var j = i;
                cc[i].OnWrite = (_, v) =>
                {
                    tooLate[j] = running && ((v - Counter) & Top) <= 1 ? Edge(chip.Now) + 2 * period : 0;
                    Plan();
                };
            }
            chip.LowClockChanged += () =>
            {
                if(chip.LowClock)
                {
                    foreach(var w in waiting.ToArray())
                    {
                        Later(w);
                    }
                    waiting.Clear();
                }
            };
        }

        public override void Reset()
        {
            base.Reset();
            running = false;
            held = 0;
            plan = null;
            waiting.Clear();
            Array.Clear(tooLate, 0, n);
        }

        public uint Counter => running ? (uint)((held + (Edge(chip.Now) - zero) / period) & Top) : (uint)held;

        private void Set(uint value)
        {
            held = value;
            period = regs.Reg("PRESCALER").Value + 1;
            zero = Edge(chip.Now);
        }

        private void Later(Action act)
        {
            if(!chip.LowClock)
            {
                waiting.Add(act);           // nothing counts, and nothing happens, until the clock runs
                return;
            }
            regs.At(TimeOf(Edge(chip.Now + Half - 1) + 1), () =>
            {
                act();
                Plan();
            });
        }

        private void Plan()
        {
            chip.Cancel(plan);
            plan = null;
            if(!running)
            {
                return;
            }
            var edge = Edge(chip.Now);
            var steps = (edge - zero) / period;
            var count = (held + steps) & Top;
            var best = Top + 1 - count;                                     // the overflow
            foreach(var c in cc)
            {
                var d = (c.Value - count) & Top;
                best = Math.Min(best, d == 0 ? Top + 1 : d);
            }
            if(Wanted("TICK"))
            {
                best = 1;
            }
            plan = regs.At(TimeOf(zero + (steps + best) * period), () =>
            {
                plan = null;
                Hit();
                Plan();
            });
        }

        // the counter has just gone up
        private void Hit()
        {
            var now = Counter;
            Tell("TICK");
            if(now == 0)
            {
                Tell("OVRFLW");
            }
            for(var i = 0; i < n; i++)
            {
                if(cc[i].Value == now && !(tooLate[i] > Edge(chip.Now)))
                {
                    Tell($"COMPARE{i}");
                }
            }
        }

        private bool Wanted(string ev) => Routed(ev) || regs.Enabled(ev);
        private bool Routed(string ev) => evten.Fields.TryGetValue(ev, out var f) && f.On;

        private void Tell(string ev)
        {
            if(Wanted(ev))
            {
                regs.Event(regs.Events[ev], true, Routed(ev));
            }
        }

        // the number of the last edge at or before a time, and an edge's time: 1 s / 32768 = 244140625 / 8 ps
        private static ulong Edge(ulong ps) => ps * 8 / 244140625;
        private static ulong TimeOf(ulong edge) => (edge * 244140625 + 7) / 8;

        private bool running;
        private ulong held, zero, period = 1;
        private NrfEvent plan;
        private readonly int n;
        private readonly NrfReg evten;
        private readonly NrfReg[] cc;
        private readonly ulong[] tooLate;
        private readonly List<Action> waiting = new List<Action>();
        private const ulong Top = 0xFFFFFF;
        private const ulong Half = 15258789;
    }
}

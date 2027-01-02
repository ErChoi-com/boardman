//
// GRTC of Nordic's nRF54L chips: one clock that never stops.
//
using System;
using System.Collections.Generic;

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // Microseconds since it was started, in 52 bits, with twelve compare registers. The slow clock that carries it through sleep isn't shown.
    public class BoardmanNrfGrtc : NrfBlock
    {
        public BoardmanNrfGrtc(IMachine machine, string data, string block = "GRTC") : base(machine, data, block)
        {
            regs.On("START", () =>
            {
                if(!running)
                {
                    running = true;
                    from = chip.Now - chip.Now % NrfChip.Us;
                    PlanAll();
                }
            });
            regs.On("STOP", () =>
            {
                held = Count;
                running = false;
                PlanAll();
            });
            regs.On("CLEAR", () =>
            {
                held = 0;
                from = chip.Now - chip.Now % NrfChip.Us;
                PlanAll();
            });
            regs.On("PWMSTART", () => regs.NotModelled("PWM"));
            regs.On("PWMSTOP", () => { });
            regs.Reg("MODE").OnWrite = (_, __) => PlanAll();
            for(var i = 0; regs.Has($"CC{i}.CCL"); i++)
            {
                var n = i;
                plans.Add(null);
                regs.On($"CAPTURE{n}", () =>
                {
                    Compare(n, false);
                    Set(n, Count);
                });
                regs.Reg($"CC{n}.CCL").OnWrite = (_, __) => Compare(n, false);
                regs.Reg($"CC{n}.CCH").OnWrite = (_, __) => Compare(n, true);
                regs.Reg($"CC{n}.CCEN").OnWrite = (_, v) => Compare(n, (v & 1) != 0);
                regs.Reg($"CC{n}.CCADD").OnWrite = (_, v) =>
                {
                    Set(n, ((v & 0x80000000) != 0 ? At(n) : Count) + (v & 0x7FFFFFFF));
                    Compare(n, true);
                };
            }
            for(var i = 0; regs.Has($"SYSCOUNTER{i}.SYSCOUNTERL"); i++)
            {
                var high = 0u;
                var wrapped = false;
                regs.Reg($"SYSCOUNTER{i}.SYSCOUNTERL").OnRead = () =>
                {
                    var now = Count;
                    high = (uint)(now >> 32);
                    wrapped = true;
                    return (uint)now;
                };
                regs.Reg($"SYSCOUNTER{i}.SYSCOUNTERH").OnRead = () =>
                {
                    var now = (uint)(Count >> 32);
                    return now | (wrapped && now != high ? 0x80000000 : 0) | (Counts ? 0 : 0x40000000u);
                };
            }
            regs.Reg("STATUS.LFTIMER").OnRead = () => 1;
        }

        public override void Reset()
        {
            base.Reset();
            running = false;
            held = 0;
            for(var i = 0; i < plans.Count; i++)
            {
                plans[i] = null;
            }
        }

        public ulong Count => (running ? held + (chip.Now - from) / NrfChip.Us : held) & Top;

        private bool Counts => running && (regs.Reg("MODE").Value & 2) != 0;

        private ulong At(int n) => (ulong)regs.Reg($"CC{n}.CCH").Value << 32 | regs.Reg($"CC{n}.CCL").Value;

        private void Set(int n, ulong value)
        {
            regs.Reg($"CC{n}.CCL").Value = (uint)value;
            regs.Reg($"CC{n}.CCH").Value = (uint)((value & Top) >> 32);
        }

        private void Compare(int n, bool on)
        {
            var en = regs.Reg($"CC{n}.CCEN");
            en.Value = on ? 1u : 0;
            Plan(n);
        }

        private void PlanAll()
        {
            for(var i = 0; i < plans.Count; i++)
            {
                Plan(i);
            }
        }

        private void Plan(int n)
        {
            chip.Cancel(plans[n]);
            plans[n] = null;
            if(!Counts || regs.Reg($"CC{n}.CCEN").Value == 0)
            {
                return;
            }
            var at = At(n);
            if(at <= Count)                          // a time that has passed already counts as reached
            {
                Reached(n);
                return;
            }
            var ticks = at - held;
            if(ticks > ulong.MaxValue / 2 / NrfChip.Us - from / NrfChip.Us)
            {
                return;
            }
            plans[n] = regs.At(from + ticks * NrfChip.Us, () =>
            {
                plans[n] = null;
                Reached(n);
            });
        }

        private void Reached(int n)
        {
            var again = n == 0 ? regs.Reg("INTERVAL").Value : 0;
            if(again != 0)
            {
                Set(n, At(n) + again);
                regs.Event($"COMPARE{n}");
                plans[n] = regs.At(from + (At(n) - held) * NrfChip.Us, () => Reached(n));
                return;
            }
            regs.Reg($"CC{n}.CCEN").Value = 0;
            regs.Event($"COMPARE{n}");
        }

        private const ulong Top = (1ul << 52) - 1;
        private bool running;
        private ulong held, from;
        private readonly List<NrfEvent> plans = new List<NrfEvent>();
    }
}

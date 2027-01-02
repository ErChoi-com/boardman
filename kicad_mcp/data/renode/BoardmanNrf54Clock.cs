//
// CLOCK, POWER and RESET of Nordic's nRF54L chips.
//
using System;
using System.Linq;

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class BoardmanNrf54Clock : NrfTraced
    {
        public BoardmanNrf54Clock(IMachine machine, string data, string block = "CLOCK") : base(machine, data, block)
        {
            Start("XO", "XOSTARTED", regs.OptionPs("xo_us", 400), on => chip.Crystal = on);
            Start("PLL", "PLLSTARTED", regs.OptionPs("pll_us", 10), _ => { });
            Start("LFCLK", "LFCLKSTARTED", 0, on => chip.LowClock = on);
            regs.On("XOTUNE", () => regs.After(regs.OptionPs("tune_us", 1000), () => regs.Event("XOTUNED")));
            regs.On("XOTUNEABORT", () => { });
            regs.On("CAL", () => regs.After(regs.OptionPs("cal_us", 16000), () => regs.Event("DONE")));
            regs.On("CONSTLAT", () => regs.Reg("CONSTLATSTAT").Value = 1);
            regs.On("LOWPWR", () => regs.Reg("CONSTLATSTAT").Value = 0);
            regs.Reg("RESETREAS").OnWrite = (old, v) => regs.Reg("RESETREAS").Value = reason = old & ~v;
        }

        public override void Reset()
        {
            var why = chip.Why;
            chip.ReasonTaken(why);
            var kept = new[] { "GPREGRET0", "GPREGRET1" }.Select(n => (n, regs.Reg(n).Value)).ToArray();
            base.Reset();
            foreach(var k in kept)
            {
                regs.Reg(k.n).Value = k.Value;
            }
            chip.Crystal = chip.LowClock = false;
            reason |= started ? (why == null ? regs.Field("RESETREAS", "SREQ") : why == "dog" ? regs.Field("RESETREAS", "DOG0") : regs.Field("RESETREAS", "RESETPIN")) is NrfField f ? 1u << f.At : 0 : 0;
            regs.Reg("RESETREAS").Value = reason;
            started = true;
        }

        private void Start(string what, string ev, ulong ps, Action<bool> tell)
        {
            var mine = 0;
            regs.On($"{what}START", () =>
            {
                var run = ++mine;
                regs.Reg($"{what}.RUN").Value = 1;
                if(what == "LFCLK")
                {
                    regs.Reg("LFCLK.SRCCOPY").Value = regs.Reg("LFCLK.SRC").Value;
                    ps = regs.OptionPs(regs.Reg("LFCLK.SRC").Value == 1 ? "lfxo_us" : "lfrc_us", 600);
                }
                var same = what != "LFCLK" || regs.Field("LFCLK.STAT", "SRC").Value == regs.Reg("LFCLK.SRC").Value;         // another source takes over when it's ready
                regs.After(regs.Field($"{what}.STAT", "STATE").On && same ? NrfChip.Tick16M : ps, () =>
                {
                    if(run == mine)
                    {
                        regs.Field($"{what}.STAT", "STATE").Value = 1;
                        if(what == "LFCLK")
                        {
                            regs.Field("LFCLK.STAT", "SRC").Value = regs.Reg("LFCLK.SRCCOPY").Value;
                        }
                        tell(true);
                        regs.Event(ev);
                    }
                });
            });
            regs.On($"{what}STOP", () =>
            {
                mine++;
                regs.Reg($"{what}.RUN").Value = 0;
                regs.Field($"{what}.STAT", "STATE").Value = 0;
                tell(false);
            }, 1);
        }

        private uint reason;
        private bool started;
    }
}

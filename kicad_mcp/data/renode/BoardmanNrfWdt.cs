//
// WDT of Nordic's chips.
//
using System;
using System.Linq;

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class BoardmanNrfWdt : NrfBlock
    {
        public BoardmanNrfWdt(IMachine machine, string data, string block = "WDT") : base(machine, data, block)
        {
            this.machine = machine;
            regs.On("START", () =>
            {
                if(running)
                {
                    return;
                }
                running = true;
                regs.Reg("RUNSTATUS").Value = 1;
                status = regs.Reg("RREN").Value;
                chip.LowClock = true;                 // it asks for the 32768 Hz clock by itself
                Load();
            });
            regs.Reg("REQSTATUS").OnRead = () => running ? status : regs.Reg("RREN").Value;
            foreach(var name in new[] { "CRV", "RREN", "CONFIG" })
            {
                var r = regs.Reg(name);
                r.OnWrite = (old, _) =>
                {
                    if(running)
                    {
                        r.Value = old;                // settings are locked once it runs
                    }
                };
            }
            for(var i = 0; i < 8; i++)
            {
                var bit = 1u << i;
                var r = regs.Reg($"RR{i}");
                r.OnWrite = (_, v) =>
                {
                    if(v == 0x6E524635 && running)
                    {
                        status &= ~bit;
                        if((status & regs.Reg("RREN").Value) == 0)
                        {
                            status = regs.Reg("RREN").Value;
                            Load();
                        }
                    }
                };
            }
        }

        private void Load()
        {
            if(!Counts && !watching)
            {
                watching = true;
                chip.WatchSleep();
                chip.Slept += asleep =>
                {
                    if(!running || Counts)
                    {
                        return;
                    }
                    if(asleep)
                    {
                        left = deadline > chip.Now ? deadline - chip.Now : 0;
                        run++;
                    }
                    else
                    {
                        Wait(left);
                    }
                };
            }
            Wait((ulong)(((double)regs.Reg("CRV").Value + 1) / 32768 * 1e12));
        }

        // CONFIG.SLEEP: it goes on while the processor sleeps
        private bool Counts => regs.Field("CONFIG", "SLEEP").On;

        private void Wait(ulong ps)
        {
            var mine = ++run;
            deadline = chip.Now + ps;
            regs.After(ps, () =>
            {
                if(mine != run)
                {
                    return;
                }
                regs.Event("TIMEOUT");
                regs.After(61035156, () =>          // two periods of 32768 Hz for the interrupt, then the reset
                {
                    biting = true;
                    chip.ResetCause = "DOG";
                    machine.RequestReset();
                });
            });
        }

        public override void Reset()
        {
            // a soft reset doesn't stop a running watchdog
            if(running && !biting && !(chip.Why is "DOG" or "RESETPIN" or "OFF"))
            {
                var kept = new[] { "CRV", "RREN", "CONFIG", "RUNSTATUS" }.ToDictionary(n => n, n => regs.Reg(n).Value);
                base.Reset();
                foreach(var k in kept)
                {
                    regs.Reg(k.Key).Value = k.Value;
                }
                Load();
                return;
            }
            biting = false;
            running = false;
            run++;
            base.Reset();
        }

        private bool running, biting, watching;
        private ulong deadline, left;
        private uint status;
        private int run;
        private readonly IMachine machine;
    }
}

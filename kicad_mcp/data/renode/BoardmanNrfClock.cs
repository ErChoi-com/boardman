//
// CLOCK and POWER of Nordic's nRF52 chips: one block, as they share an address and an interrupt.
//
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // the block that people ask for a record of everything that happens in the chip
    public abstract class NrfTraced : NrfBlock
    {
        protected NrfTraced(IMachine machine, string data, string block) : base(machine, data, block)
        {
        }

        // every task and event of the chip from here on, with its time; WriteTrace: "nanoseconds name" lines
        public bool Trace
        {
            get => chip.Trace != null;
            set => chip.Trace = value ? new List<(ulong, string)>() : null;
        }

        public void WriteTrace(string file)
        {
            File.WriteAllLines(file, (chip.Trace ?? new List<(ulong At, string What)>()).Select(t => $"{t.At / 1000} {t.What}"));
        }
    }

    public class BoardmanNrfClockPower : NrfTraced
    {
        public BoardmanNrfClockPower(IMachine machine, string data, string block = "CLOCK") : base(machine, data, block)
        {
            this.machine = machine;
            hfStat = regs.Reg("HFCLKSTAT");
            lfStat = regs.Reg("LFCLKSTAT");
            regs.On("HFCLKSTART", () =>
            {
                if(regs.Reg("HFCLKRUN").Value != 0 && !chip.Crystal)
                {
                    return;                         // on its way already: a second start doesn't begin again
                }
                regs.Reg("HFCLKRUN").Value = 1;
                var mine = ++hf;
                regs.After(chip.Crystal ? NrfChip.Us : regs.OptionPs("hfxo_power_up_us", 104) + regs.Field("HFXODEBOUNCE", "HFXODEBOUNCE").Value * 16 * NrfChip.Us, () =>
                {
                    if(mine == hf)
                    {
                        chip.Crystal = true;
                        hfStat.Value = 0x10001;
                        regs.Event("HFCLKSTARTED");
                    }
                });
            });
            regs.On("HFCLKSTOP", () =>
            {
                hf++;
                chip.Crystal = false;
                regs.Reg("HFCLKRUN").Value = 0;
                hfStat.Value = 0x10000;
            });
            regs.On("LFCLKSTART", () =>
            {
                var source = regs.Reg("LFCLKSRC").Value & 3;
                // running already: nothing, unless another source was chosen. Nordic's own drivers start on the RC oscillator and then start the crystal this way.
                if(regs.Reg("LFCLKRUN").Value != 0 && regs.Reg("LFCLKSRCCOPY").Value == source)
                {
                    return;
                }
                regs.Reg("LFCLKRUN").Value = 1;
                regs.Reg("LFCLKSRCCOPY").Value = source;
                var mine = ++lf;
                if(source == 1)                 // while the crystal comes up, the RC oscillator is used
                {
                    regs.After(regs.OptionPs("lfrc_us", 600), () =>
                    {
                        if(mine == lf)
                        {
                            lfStat.Value = 0x10000;
                            chip.LowClock = true;
                        }
                    });
                }
                regs.After(source == 1 ? regs.OptionPs("lfxo_us", 250000) : regs.OptionPs("lfrc_us", 600), () =>
                {
                    if(mine == lf)
                    {
                        lfStat.Value = 0x10000 | source;
                        chip.LowClock = true;
                        regs.Event("LFCLKSTARTED");
                    }
                });
            });
            regs.On("LFCLKSTOP", () =>
            {
                lf++;
                regs.Reg("LFCLKRUN").Value = 0;
                lfStat.Value = 0;
                chip.LowClock = false;
            });
            regs.On("CAL", () =>
            {
                if(!chip.Crystal)
                {
                    this.Log(LogLevel.Warning, "CLOCK: calibration needs the 32 MHz crystal running");
                }
                regs.After(regs.OptionPs("cal_us", 16000), () => regs.Event("DONE"));
            });
            regs.On("CTSTART", () =>
            {
                var mine = ++ct;
                regs.After(regs.OptionPs("ct_us", 31), () => regs.Event("CTSTARTED"));
                regs.After((ulong)Math.Max(regs.Reg("CTIV").Value, 1u) * 250000 * NrfChip.Us, () =>
                {
                    if(mine == ct)
                    {
                        regs.Event("CTTO");
                    }
                });
            });
            regs.On("CTSTOP", () =>
            {
                ct++;
                regs.After(regs.OptionPs("ct_us", 31), () => regs.Event("CTSTOPPED"));
            });
            regs.On("CONSTLAT", () => { });
            regs.On("LOWPWR", () => { });
            var cause = regs.Reg("RESETREAS");
            cause.OnWrite = (old, v) => cause.Value = old & ~v;
            regs.Reg("SYSTEMOFF").OnWrite = (_, v) =>
            {
                if((v & 1) != 0)
                {
                    Off();
                }
            };
            regs.Reg("USBREGSTATUS").OnRead = () => (vbus ? 1u : 0) | (vbusReady ? 2u : 0);
            regs.Reg("MAINREGSTATUS").OnRead = () => HighVoltage ? 1u : 0;
            regs.Reg("POFCON").OnWrite = (_, v) =>
            {
                if((v & 1) != 0)
                {
                    regs.NotModelled("the power-fail warning (POFCON)");
                }
            };
            for(var i = 0; regs.Has($"RAM{i}.POWER"); i++)
            {
                var ram = regs.Reg($"RAM{i}.POWER");
                regs.Reg($"RAM{i}.POWERSET").OnWrite = (_, v) => ram.Value |= v;
                regs.Reg($"RAM{i}.POWERCLR").OnWrite = (_, v) => ram.Value &= ~v;
            }
        }

        public override uint ReadDoubleWord(long offset)
        {
            WatchSleep();
            return base.ReadDoubleWord(offset);
        }

        public override void WriteDoubleWord(long offset, uint value)
        {
            WatchSleep();
            base.WriteDoubleWord(offset, value);
        }

        private void WatchSleep()
        {
            if(!watching)
            {
                watching = true;
                chip.WatchSleep();
                chip.Slept += asleep => regs.Event(asleep ? "SLEEPENTER" : "SLEEPEXIT");
            }
        }

        public override void Reset()
        {
            var keep = regs.Reg("RESETREAS").Value;
            var retained = new[] { "GPREGRET", "GPREGRET2" }.ToDictionary(r => r, r => regs.Reg(r).Value);
            var why = chip.ResetCause ?? (started ? "SREQ" : null);
            chip.ReasonTaken(why);
            base.Reset();
            if(why != null)
            {
                regs.Reg("RESETREAS").Value = keep;
                if(regs.Reg("RESETREAS").Fields.TryGetValue(why, out var bit))
                {
                    bit.Value = 1;
                }
                if(why == "SREQ" || why == "LOCKUP" || why == "OFF")       // the register keeps its value only in these
                {
                    foreach(var r in retained)
                    {
                        regs.Reg(r.Key).Value = r.Value;
                    }
                }
            }
            started = true;
            hf++;
            lf++;
            ct++;
            chip.Crystal = false;
            chip.LowClock = false;
            off = false;
            if(vbus)
            {
                regs.At(chip.Now + NrfChip.Us, () => regs.Event("USBDETECTED"));
                regs.At(chip.Now + NrfChip.Us * 2, () => regs.Event("USBPWRRDY"));
            }
        }


        // USB power comes and goes (volts at VBUS)
        public void SetVbus(double volts)
        {
            var on = volts >= 4.35;
            if(on == vbus)
            {
                return;
            }
            vbus = chip.Vbus = on;
            vbusReady = false;
            regs.Event(on ? "USBDETECTED" : "USBREMOVED");
            if(on)
            {
                regs.After(regs.OptionPs("usb_ready_us", 1000), () =>
                {
                    vbusReady = vbus;
                    if(vbus)
                    {
                        regs.Event("USBPWRRDY");
                    }
                });
            }
            if(off && on)
            {
                Wake("VBUS");
            }
        }

        private void Off()
        {
            off = true;
            chip.WakeUp = () => Wake("OFF");
            this.Log(LogLevel.Info, "System OFF: a pin that wakes, USB power or a reset starts the chip again");
            foreach(var cpu in machine.SystemBus.GetCPUs())
            {
                cpu.IsHalted = true;
            }
            if(chip.WakesAlready != null && chip.WakesAlready())
            {
                Wake("OFF");
            }
        }

        private void Wake(string why)
        {
            if(!off)
            {
                return;
            }
            off = false;
            chip.WakeUp = null;
            chip.ResetCause = why;
            foreach(var cpu in machine.SystemBus.GetCPUs())
            {
                cpu.IsHalted = false;
            }
            machine.RequestReset();
        }

        public bool HighVoltage { get; set; }            // supplied through VDDH
        public bool IsOff => off;

        private bool vbus, vbusReady, off, watching, started = true;
        private int hf, lf, ct;
        private readonly NrfReg hfStat, lfStat;
        private readonly IMachine machine;
    }
}

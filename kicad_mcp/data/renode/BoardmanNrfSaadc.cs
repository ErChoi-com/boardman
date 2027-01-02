//
// SAADC, the ADC of Nordic's nRF52 chips. Product specification nRF52840 v1.11, chapter SAADC.
//
using System;
using System.Collections.Generic;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // Results come from volts: what SetPinVolts says, else the level of the pin.
    public class BoardmanNrfSaadc : NrfBlock
    {
        public BoardmanNrfSaadc(IMachine machine, string data, string block = "SAADC") : base(machine, data, block)
        {
            this.machine = machine;
            pins = NrfPins.Of(chip);
            analog = regs.Options["pins"].Select(p => (int)p).ToArray();
            acquire = regs.Options["acquire_us"]?.Select(t => (double)t).ToArray() ?? new double[] { 3, 5, 10, 15, 20, 40 };
            regs.On("START", () =>
            {
                if(!On)
                {
                    return;
                }
                at = regs.Reg("RESULT.PTR").Value;
                room = (int)regs.Reg("RESULT.MAXCNT").Value;
                count = 0;
                regs.Reg("RESULT.AMOUNT").Value = 0;
                started = true;
                regs.After(NrfChip.Tick16M, () => regs.Event("STARTED"));
            });
            regs.On("SAMPLE", () =>
            {
                if(On)
                {
                    Sample();
                    if(regs.Field("SAMPLERATE", "MODE").On && !ticking)
                    {
                        ticking = true;
                        Tick(run);
                    }
                }
            });
            regs.On("STOP", () =>
            {
                var open = started;
                Abort();
                regs.After(NrfChip.Tick16M, () =>
                {
                    if(open)
                    {
                        regs.Event("END");                          // the results so far are in RAM, AMOUNT says how many
                    }
                    regs.Event("STOPPED");
                });
            });
            regs.On("CALIBRATEOFFSET", () =>
            {
                if(On)
                {
                    regs.After(regs.OptionPs("calibrate_us", 100), () => regs.Event("CALIBRATEDONE"));
                }
            });
            regs.Reg("STATUS").OnRead = () => converting ? 1u : 0;
            regs.Reg("ENABLE").OnWrite = (_, v) =>
            {
                if(v == 0)
                {
                    Abort();
                }
            };
        }

        private void Abort()
        {
            run++;
            started = converting = ticking = false;
            held.Clear();
            waiting = 0;
        }

        private void Tick(int mine)
        {
            regs.After(regs.Field("SAMPLERATE", "CC").Value * NrfChip.Tick16M, () =>
            {
                if(mine == run)
                {
                    Sample();
                    Tick(mine);
                }
            });
        }

        private void Sample()
        {
            if(converting)
            {
                if(waiting++ == 0)
                {
                    this.Log(LogLevel.Warning, "SAADC: SAMPLE comes faster than the channels can be converted");
                }
                return;
            }
            var list = Enumerable.Range(0, 8).Where(i => regs.Has($"CH{i}.PSELP") && regs.Reg($"CH{i}.PSELP").Value != 0).ToArray();
            if(list.Length == 0)
            {
                return;
            }
            converting = true;
            Convert(list, 0, run);
        }

        // the channels one after another, lowest first; each takes its acquisition time and the conversion
        private void Convert(int[] list, int i, int mine)
        {
            if(i == list.Length)
            {
                converting = false;
                if(waiting > 0)
                {
                    waiting = 0;
                    Sample();
                }
                return;
            }
            var ch = list[i];
            var more = 1 << (int)regs.Reg("OVERSAMPLE").Value;
            var burst = more > 1 && Of(ch, "BURST") != 0;
            var us = acquire[Math.Min((int)Of(ch, "TACQ"), acquire.Length - 1)] + regs.Option("convert_us", 2);
            var left = burst ? more : 1;
            void One()
            {
                regs.After((ulong)(us * NrfChip.Us), () =>
                {
                    if(mine != run)
                    {
                        return;
                    }
                    regs.Event("DONE");
                    held.TryGetValue(ch, out var sum);
                    held[ch] = sum = (sum.Sum + Value(ch), sum.N + 1);
                    if(sum.N >= more)
                    {
                        held.Remove(ch);
                        Result(ch, (int)Math.Floor(sum.Sum / sum.N + 1e-9));
                    }
                    if(mine != run)
                    {
                        return;
                    }
                    if(--left > 0)
                    {
                        One();
                    }
                    else
                    {
                        Convert(list, i + 1, mine);
                    }
                });
            }
            One();
        }

        private void Result(int ch, int value)
        {
            regs.Event("RESULTDONE");
            if(value >= (short)regs.Reg($"CH{ch}.LIMIT").Fields["HIGH"].Value)
            {
                regs.Event($"CH{ch}.LIMITH");
            }
            if(value <= (short)regs.Reg($"CH{ch}.LIMIT").Fields["LOW"].Value)
            {
                regs.Event($"CH{ch}.LIMITL");
            }
            if(!started || count >= room)
            {
                return;
            }
            machine.SystemBus.WriteWord(at + 2 * (ulong)count, (ushort)value);
            regs.Reg("RESULT.AMOUNT").Value = (uint)++count;
            if(count == room)
            {
                started = false;
                regs.Event("END");
            }
        }

        // the exact figure in steps, not yet rounded, cut to the range
        private double Value(int ch)
        {
            var differential = Of(ch, "MODE") != 0;
            var gain = new[] { 1.0 / 6, 1.0 / 5, 1.0 / 4, 1.0 / 3, 1.0 / 2, 1, 2, 4 }[Of(ch, "GAIN")];
            var reference = Of(ch, "REFSEL") == 0 ? regs.Option("reference_v", 0.6) : Supply / 4;
            var bits = new[] { 8, 10, 12, 14, 14, 14, 14, 14 }[regs.Reg("RESOLUTION").Value];
            var v = Volts(ch, regs.Reg($"CH{ch}.PSELP").Value, Of(ch, "RESP")) - (differential ? Volts(ch, regs.Reg($"CH{ch}.PSELN").Value, Of(ch, "RESN")) : 0);
            var x = v * gain / reference * (1 << (differential ? bits - 1 : bits));
            return differential ? Math.Clamp(x, -(1 << (bits - 1)), (1 << (bits - 1)) - 1) : Math.Clamp(x, 0, (1 << bits) - 1);
        }

        private double Volts(int ch, uint input, uint ladder)
        {
            if(input >= 1 && input <= analog.Length)
            {
                var pin = analog[input - 1];
                if(volts.TryGetValue(pin, out var v))
                {
                    return Math.Clamp(v, 0, Supply);
                }
                if(pins.OutsideLevel(pin) != null || pins.Output(pin) != null)
                {
                    return pins.Level(pin) ? Supply : 0;
                }
                if(ladder != 0)
                {
                    return new[] { 0, 0, Supply, Supply / 2 }[ladder];
                }
                if(told.Add(pin))
                {
                    this.Log(LogLevel.Warning, "SAADC reads P{0}.{1:00}, which nothing drives: 0 V", pin / 32, pin % 32);
                }
                return 0;
            }
            switch(input)
            {
                case 9:
                    return Supply;
                case 0xD:
                    return SupplyHigh / 5;
                default:
                    return 0;
            }
        }

        private uint Of(int ch, string field) => regs.Reg($"CH{ch}.CONFIG").Fields[field].Value;
        private bool On => regs.Reg("ENABLE").Value != 0;

        public void SetPinVolts(int pin, double v)
        {
            volts[pin] = v;
            // a digital input sees it too: high from 0.7 VDD, low to 0.3 VDD, between them as it was
            if(v >= 0.7 * Supply || v <= 0.3 * Supply)
            {
                pins.Outside(pin, v >= 0.7 * Supply);
            }
        }

        // a simulated circuit may ring a little below ground
        public double Supply { get => supply; set => supply = Math.Max(0, value); }
        public double SupplyHigh { get => supplyHigh; set => supplyHigh = Math.Max(0, value); }

        private double supply = 3.0, supplyHigh = 3.0;

        public override void Reset()
        {
            base.Reset();
            Abort();
            count = room = 0;
        }

        private bool started, converting, ticking;
        private uint at;
        private int room, count, run, waiting;
        private readonly int[] analog;
        private readonly double[] acquire;
        private readonly Dictionary<int, (double Sum, int N)> held = new Dictionary<int, (double, int)>();
        private readonly Dictionary<int, double> volts = new Dictionary<int, double>();
        private readonly HashSet<int> told = new HashSet<int>();
        private readonly NrfPins pins;
        private readonly IMachine machine;
    }
}

//
// PWM of Nordic's nRF52 chips. Product specification nRF52840 v1.11, chapter PWM.
//
using System;
using System.Collections.Generic;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class BoardmanNrfPwm : NrfBlock, INrfWave
    {
        public BoardmanNrfPwm(IMachine machine, string data, string block) : base(machine, data, block)
        {
            Name = block.ToLowerInvariant();
            this.machine = machine;
            pins = NrfPins.Of(chip);
            for(var s = 0; s < 2; s++)
            {
                var j = s;
                regs.On($"SEQSTART{s}", () => Begin(j));
            }
            regs.On("STOP", () =>
            {
                if(state == State.Off)
                {
                    regs.After(NrfChip.Tick16M, () => regs.Event("STOPPED"));
                }
                else
                {
                    stopping = true;                   // at the end of this period
                    next = -1;
                }
            }, 1);
            regs.On("NEXTSTEP", () =>
            {
                if(state == State.Playing && ByTask)
                {
                    step = true;
                }
            });
            regs.Reg("ENABLE").OnWrite = (_, __) => Wire();
            for(var c = 0; c < 4; c++)
            {
                regs.Reg($"PSEL.OUT{c}").OnWrite = (_, __) => Wire();
            }
        }

        public string Name { get; }

        // what it puts on a pin: hertz and share of time high, as the values of this period have it; null: nothing that moves
        public (double Hz, double Duty)? Wave(int pin)
        {
            var c = Array.IndexOf(wired, pin);
            if(c < 0 || state == State.Off)
            {
                return null;
            }
            var share = Math.Min((double)(compare[c] & 0x7FFF) / top, 1);
            var hz = 16e6 / (1 << (int)regs.Reg("PRESCALER").Value) / top / (regs.Reg("MODE").Value != 0 ? 2 : 1);
            return (hz, (compare[c] & 0x8000) != 0 ? share : 1 - share);
        }

        public override void Reset()
        {
            base.Reset();
            run++;
            state = State.Off;
            stopping = step = false;
            next = -1;
            Wire();
        }

        // ------------------------------------------------------------------ sequences
        private void Begin(int s)
        {
            if(regs.Reg("ENABLE").Value == 0)
            {
                return;
            }
            stopping = false;
            loops = (int)regs.Reg("LOOP").Value;
            if(state == State.Off)
            {
                state = State.Holding;
                next = s;
                run++;
                Period(run);
            }
            else
            {
                next = s;                              // the period that runs is finished first
            }
        }

        private void Load(int s)
        {
            sequence = s;
            at = regs.Reg($"SEQ{s}.PTR").Value;
            steps = (int)regs.Reg($"SEQ{s}.CNT").Value / Width;
            position = 0;
            state = State.Playing;
            left = 0;
            tail = -1;
            regs.Event($"SEQSTARTED{s}");
        }

        // one period of the counter: first what changes at its start, then the edges, then its end
        private void Period(int mine)
        {
            if(next >= 0)
            {
                Load(next);
                next = -1;
            }
            if(state == State.Playing)
            {
                Advance();
            }
            top = decoder == 3 && shape > 0 ? shape : (int)regs.Reg("COUNTERTOP").Value;
            top = Math.Max(top, 1);
            var tick = NrfChip.Tick16M << (int)regs.Reg("PRESCALER").Value;
            var updown = regs.Reg("MODE").Value != 0;
            var length = (ulong)top * (updown ? 2u : 1u);
            var edges = new SortedSet<ulong>();
            for(var c = 0; c < 4; c++)
            {
                var cmp = (ulong)(compare[c] & 0x7FFF);
                Put(c, High(c, 0, updown, length));
                if(cmp > 0 && cmp < (ulong)top)
                {
                    edges.Add(cmp);
                    if(updown)
                    {
                        edges.Add(length - cmp);
                    }
                }
            }
            var start = chip.Now;
            foreach(var e in edges)
            {
                regs.At(start + e * tick, () =>
                {
                    if(mine == run)
                    {
                        for(var c = 0; c < 4; c++)
                        {
                            Put(c, High(c, e, updown, length));
                        }
                    }
                });
            }
            regs.At(start + length * tick, () =>
            {
                if(mine != run)
                {
                    return;
                }
                regs.Event("PWMPERIODEND");
                EndOfPeriod();
                if(mine != run)
                {
                    return;
                }
                if(stopping)
                {
                    stopping = false;
                    state = State.Off;
                    run++;
                    for(var c = 0; c < 4; c++)
                    {
                        Idle(c);
                    }
                    regs.Event("STOPPED");
                    return;
                }
                Period(mine);
            });
        }

        // polarity bit 0: low until the compare value, then high (first edge rising); 1: high first. Up and down mirrors it.
        private bool High(int c, ulong count, bool updown, ulong length)
        {
            var cmp = (ulong)(compare[c] & 0x7FFF);
            var x = updown && count >= length / 2 ? length - count : count;
            var beyond = updown && count >= length / 2 ? x > cmp : x >= cmp;
            return (compare[c] & 0x8000) != 0 ? !beyond : beyond && cmp < (ulong)top;
        }

        private bool ByTask => regs.Field("DECODER", "MODE").On;
        private int Width => new[] { 1, 2, 4, 4 }[decoder = (int)regs.Field("DECODER", "LOAD").Value];

        // at the start of a period while a sequence plays: the next value, or the same again
        private void Advance()
        {
            if(tail >= 0)
            {
                return;
            }
            if(position == 0 && left == 0)
            {
                Take();
                return;
            }
            if(ByTask ? step : left <= 0)
            {
                Take();
            }
        }

        private void Take()
        {
            step = false;
            if(position >= steps)
            {
                return;
            }
            var w = Width;
            var v = Enumerable.Range(0, w).Select(i => machine.SystemBus.ReadWord(at + 2 * (ulong)(position * w + i))).ToArray();
            for(var c = 0; c < 4; c++)
            {
                compare[c] = w == 1 ? v[0] : w == 2 ? v[c / 2] : decoder == 3 && c == 3 ? (ushort)0 : v[c];
            }
            shape = decoder == 3 ? v[3] & 0x7FFF : 0;
            position++;
            left = (int)regs.Reg($"SEQ{sequence}.REFRESH").Value + 1;
            if(position == steps)
            {
                regs.Event($"SEQEND{sequence}");           // the last value has begun
            }
        }

        private void EndOfPeriod()
        {
            if(state != State.Playing)
            {
                return;
            }
            if(tail > 0)
            {
                if(--tail == 0)
                {
                    Finished();
                }
                return;
            }
            left--;
            if(position < steps || (!ByTask && left > 0) || (ByTask && !step && steps > 1 && position < steps))
            {
                return;
            }
            tail = (int)regs.Reg($"SEQ{sequence}.ENDDELAY").Value;
            if(tail == 0)
            {
                Finished();
            }
        }

        private void Finished()
        {
            var s = sequence;
            state = State.Holding;                     // the last value goes on
            if(stopping || next >= 0 || loops == 0)
            {
                return;
            }
            if(s == 0)
            {
                next = 1;
            }
            else if(--loops > 0)
            {
                next = 0;
            }
            else
            {
                regs.Event("LOOPSDONE");
            }
        }

        // ------------------------------------------------------------------ pins
        private void Wire()
        {
            for(var c = 0; c < 4; c++)
            {
                var pin = regs.Reg("ENABLE").Value != 0 ? NrfPins.Number(regs.Reg($"PSEL.OUT{c}")) : -1;
                if(pin != wired[c])
                {
                    if(wired[c] >= 0)
                    {
                        pins.Release(wired[c], this);
                    }
                    wired[c] = pin;
                    if(pin >= 0)
                    {
                        pins.Take(pin, this, pins.Register(pin));
                    }
                }
            }
        }

        private void Put(int c, bool level)
        {
            if(wired[c] >= 0)
            {
                pins.Drive(wired[c], this, level);
            }
        }

        // stopped: the level in GPIO's OUT register
        private void Idle(int c)
        {
            if(wired[c] >= 0)
            {
                pins.Drive(wired[c], this, pins.Register(wired[c]));
            }
        }

        private enum State
        {
            Off,
            Playing,
            Holding,
        }

        private State state;
        private bool stopping, step;
        private int next = -1, loops, sequence, steps, position, left, tail = -1, top, decoder, shape, run;
        private uint at;
        private readonly ushort[] compare = new ushort[4];
        private readonly int[] wired = { -1, -1, -1, -1 };
        private readonly NrfPins pins;
        private readonly IMachine machine;
    }
}

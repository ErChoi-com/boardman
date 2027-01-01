//
// The general-purpose, advanced and basic timers of the STM32 (TIM1 to TIM22), written to the timer chapters of RM0091 (F0),
// RM0008 (F1), RM0090 (F4), RM0385 (F7), RM0433 (H7) and RM0376 (L0). It stands in for Renode's Timers.STM32_Timer, which counts
// ARR ticks a period instead of ARR + 1, drops the fraction of its prescaled clock, asks for DMA whenever an interrupt is due,
// keeps no BDTR and no CCxNE, and has no output to start another timer or a converter.
//
// The counter isn't stepped: it is worked out from the time since it last changed its ways, in whole nanoseconds and the rest of one,
// so a period is exact over any number of periods. An event is set up only for what somebody waits for (an enabled interrupt or
// DMA request, a preloaded register that becomes active, one-pulse mode, a connected trigger output, an output's edge); the flags of
// the others are found when the status register is read.
//
// Outputs: 0 to 3 are OC1 to OC4 as they leave the chip (CCxE, polarity, MOE); the interrupt lines as Renode's class names them;
// UpdateDma, TriggerDma, CommutationDma and Channel1Dma to Channel4Dma, a pulse for each request; TRGO, by CR2.MMS.
// Inputs: 0 to 3 are TI1 to TI4, 16 to 19 ITR0 to ITR3, 255 resets the timer.
// edgesUpToHz: OCx follows each edge of a waveform up to this many periods a second. Above it an output stands still, and its duty is
// in the registers (0: every edge, whatever the speed).
//
// Not modelled, and logged when firmware asks for it: the external trigger input (ETR), OCxREF clear, the combined, asymmetric and
// retriggerable modes (OCxM bit 3), channels 5 and 6, TIM2's option registers. A break comes only from EGR.BG. Input filters and dead
// time are kept, without effect.
//
// SPDX-License-Identifier: MIT
//
using System;
using System.Collections.Generic;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Core.Structure;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.Timers
{
    [AllowedTranslations(AllowedTranslation.ByteToDoubleWord | AllowedTranslation.WordToDoubleWord)]
    public class BoardmanTimer : IDoubleWordPeripheral, IKnownSize, INumberedGPIOOutput, IGPIOReceiver, IHasFrequency,
        IRegisterablePeripheral<IGPIOReceiver, NumberRegistrationPoint<int>>, IRegisterablePeripheral<IGPIOReceiver, NullRegistrationPoint>
    {
        public BoardmanTimer(IMachine machine, ulong frequency, uint initialLimit, bool mainOutput = false, uint edgesUpToHz = 2000)
        {
            this.machine = machine;
            this.mainOutput = mainOutput;
            this.edgesUpToHz = edgesUpToHz;
            clock = frequency;
            widest = initialLimit;
            Connections = Enumerable.Range(0, Channels).ToDictionary(i => i, i => (IGPIO)new GPIO());
            machine.ClockSource.AddClockEntry(new ClockEntry(ulong.MaxValue, Nanoseconds, Due, this, "next event", false, workMode: WorkMode.OneShot));
            Reset();
        }

        public void Reset()
        {
            Array.Clear(reg, 0, reg.Length);
            Array.Clear(ccrNow, 0, Channels);
            Array.Clear(matched, 0, Channels);
            Array.Clear(edges, 0, Channels);
            reg[Arr] = arrNow = widest;
            pscNow = rcrNow = repetitions = 0;
            flags = 0;
            burst = 0;
            ccerNow = ccmr1Now = ccmr2Now = 0;
            gate = true;
            down = heading = false;
            Hold(0);
            Settle();
        }

        // ---- registers
        public uint ReadDoubleWord(long offset)
        {
            var r = (int)(offset >> 2);
            if(r >= reg.Length)
            {
                this.LogUnhandledRead(offset);
                return 0;
            }
            switch(r)
            {
            case Sr:
                Now();
                return flags;
            case Cnt:
                Now();
                return Count;
            case Cr1:
                Now();
                return (reg[Cr1] & ~DirBit) | (GoingDown ? DirBit : 0);
            case Egr:
                return 0;
            case Dmar:
                return DmaAccess(false, 0);
            }
            if(r >= Ccr1 && r < Ccr1 + Channels && IsInput(r - Ccr1) && machine.SystemBus.TryGetCurrentCPU(out _))
            {
                flags &= ~(2u << (r - Ccr1));
                Interrupts();
            }
            return reg[r];
        }

        public void WriteDoubleWord(long offset, uint value)
        {
            var r = (int)(offset >> 2);
            if(r >= reg.Length)
            {
                this.LogUnhandledWrite(offset, value);
                return;
            }
            Now();
            heading = GoingDown;
            switch(r)
            {
            case Cr1:
                WriteControl(value);
                break;
            case Smcr:
                reg[Smcr] = value;
                if((value & 1 << 14) != 0 || (value >> 4 & 7) == 7)
                {
                    this.Log(LogLevel.Warning, "the external trigger input (ETR) is not modelled");
                }
                gate = SlaveMode != Gated || TriggerLevel();
                Hold(Count);
                break;
            case Sr:
                flags &= value;
                break;
            case Egr:
                Generate(value);
                break;
            case Cnt:
                Hold(Math.Min(value, widest));
                break;
            case Arr:
                reg[Arr] = value & widest;
                if((reg[Cr1] & ArpeBit) == 0)
                {
                    var count = Count;
                    arrNow = reg[Arr];
                    Hold(count);
                }
                break;
            case Psc:
                reg[Psc] = value & 0xFFFF;
                break;
            case Ccmr1:
            case Ccmr2:
                WriteMode(r, value);
                break;
            case Ccer:
                reg[Ccer] = value;
                if(!Commutated)
                {
                    ccerNow = value;
                }
                break;
            case Bdtr:
                reg[Bdtr] = value;
                break;
            case Dmar:
                DmaAccess(true, value);
                break;
            default:
                if(r >= Ccr1 && r < Ccr1 + Channels)
                {
                    WriteCompare(r - Ccr1, value & widest);
                    break;
                }
                reg[r] = value;
                break;
            }
            Settle();
        }

        private void WriteControl(uint value)
        {
            var was = reg[Cr1];
            var count = Count;
            var changed = ((was ^ value) & (EnableBit | DirBit | CenterBits)) != 0;
            reg[Cr1] = value;
            if((value & CenterBits) == 0)
            {
                down = (value & DirBit) != 0;
            }
            if(changed)
            {
                Hold(count);
            }
            if(((was ^ value) & EnableBit) != 0 && MasterMode == 1)
            {
                TRGO.Set((value & EnableBit) != 0);
            }
        }

        private void WriteMode(int r, uint value)
        {
            for(var i = r == Ccmr1 ? 0 : 2; i < (r == Ccmr1 ? 2 : 4); i++)
            {
                if(!IsInput(i)) matched[i] = Reference(i);      // a mode that waits for a match starts from the level that is there
            }
            reg[r] = value;
            if((value & 1 << 16 | value & 1 << 24) != 0)
            {
                this.Log(LogLevel.Warning, "the combined, asymmetric and retriggerable modes (OCxM bit 3) are not modelled");
            }
            if(!Commutated)
            {
                if(r == Ccmr1) ccmr1Now = value;
                else ccmr2Now = value;
            }
            for(var i = r == Ccmr1 ? 0 : 2; i < (r == Ccmr1 ? 2 : 4); i++)
            {
                if(!IsInput(i) && !Preloads(i)) ccrNow[i] = reg[Ccr1 + i];
            }
        }

        private void WriteCompare(int i, uint value)
        {
            if(IsInput(i))
            {
                return;                     // read-only there
            }
            reg[Ccr1 + i] = value;
            if(!Preloads(i))
            {
                ccrNow[i] = value;
            }
        }

        private void Generate(uint value)
        {
            if((value & 1) != 0)
            {
                Restart();
                if(MasterMode == 0) TRGO.Blink();
            }
            for(var i = 0; i < Channels; i++)
            {
                if((value & 2u << i) != 0)
                {
                    if(IsInput(i)) Capture(i);
                    else Matched(i);
                }
            }
            if((value & 1 << 5) != 0) Commutate();
            if((value & 1 << 6) != 0) Triggered();
            if((value & 1 << 7) != 0)
            {
                reg[Bdtr] &= ~MoeBit;
                flags |= 1 << 7;
            }
        }

        // The counter starts a period anew, by UG or by its trigger.
        private void Restart()
        {
            if((reg[Cr1] & UdisBit) == 0) Activate();
            heading = false;
            Hold(down && !Centered ? arrNow : 0);
            if((reg[Cr1] & UdisBit) == 0) Tell((reg[Cr1] & UrsBit) == 0);
        }

        // DMAR: the register that CR1's address, DCR.DBA and the place in the burst point to.
        private uint DmaAccess(bool write, uint value)
        {
            var at = (long)((reg[Dcr] & 31) + burst) << 2;
            burst = burst >= (reg[Dcr] >> 8 & 31) ? 0 : burst + 1;
            if(at == Dmar << 2)
            {
                return 0;
            }
            if(write)
            {
                WriteDoubleWord(at, value);
            }
            var got = write ? 0 : ReadDoubleWord(at);
            if(burst > 0)
            {
                lastRequest?.Blink();       // one request of the timer's moves the whole burst
            }
            return got;
        }

        // ---- the counter
        // Steps of the counter's clock since `since`, and the place in the period they lead to. `from` is where the counter stood then, as a
        // number of steps from the period's start; below 0 while a counter that stands above ARR still runs to its end.
        private Int128 Steps(ulong at) => Ticking ? ((Int128)(at - since) * clock - rest) / Divided : 0;

        private Int128 Divided => (Int128)Nanoseconds * (pscNow + 1);

        private uint At(Int128 n)
        {
            if(n < 0)
            {
                return (uint)(down ? arrNow - (long)n : (long)widest + 1 + (long)n);
            }
            var p = (long)(n % Period);
            return (uint)(Centered ? (p <= arrNow ? p : 2L * arrNow - p) : down ? arrNow - p : p);
        }

        private uint Count => At(position);

        private bool GoingDown => Centered ? position >= 0 && (long)(position % Period) >= arrNow && arrNow > 0 : down;

        private long Period => Math.Max(1, Centered ? 2L * arrNow : (long)arrNow + 1);

        private bool Centered => (reg[Cr1] & CenterBits) != 0;

        private bool Ticking => (reg[Cr1] & EnableBit) != 0 && gate && arrNow > 0 && !CountsEdges;

        private bool CountsEdges => SlaveMode >= 1 && SlaveMode <= 3 || SlaveMode == External;

        // From now on the counter goes on from `count`.
        private void Hold(uint count)
        {
            since = Time;
            rest = 0;
            count = Centered ? Math.Min(count, arrNow) : count;
            from = Centered ? (heading ? 2L * arrNow - count : count) : down ? (long)arrNow - count : count > arrNow ? (long)count - widest - 1 : count;
            position = from;
        }

        private ulong Time => machine.ClockSource.CurrentValue.Ticks;

        // Everything up to this moment: the flags of what has passed without anyone waiting for it.
        private void Now()
        {
            if(busy)
            {
                return;
            }
            if(machine.SystemBus.TryGetCurrentCPU(out var cpu))
            {
                cpu.SyncTime();
            }
            Pass(from + Steps(Time));
        }

        private void Pass(Int128 to)
        {
            if(to <= position)
            {
                return;
            }
            var was = position;
            position = to;
            for(var i = 0; i < Channels; i++)
            {
                if(!IsInput(i) && Matches(i, was, to) > 0)
                {
                    flags |= 2u << i;
                    Meet(i, Matches(i, was, to));
                }
            }
            if((reg[Cr1] & UdisBit) == 0)
            {
                var n = Ends(to) - Ends(was);
                if(n > 0)
                {
                    if(n > repetitions)
                    {
                        flags |= 1;
                        repetitions = rcrNow - (uint)((n - repetitions - 1) % (rcrNow + 1));
                        if((reg[Bdtr] & AoeBit) != 0) reg[Bdtr] |= MoeBit;
                    }
                    else
                    {
                        repetitions -= (uint)n;
                    }
                }
            }
        }

        // How often the counter has come to its end (or, centred, to either end) by step n.
        private Int128 Ends(Int128 n) => n < 0 ? 0 : n / (Centered ? Math.Max(1, (long)arrNow) : Period);

        private static Int128 Floor(Int128 a, long b) => a >= 0 ? a / b : -((-a + b - 1) / b);

        // The places in a period where channel i's compare flag comes.
        private IEnumerable<long> Places(int i)
        {
            long c = ccrNow[i];
            if(c > arrNow)
            {
                yield break;
            }
            if(!Centered)
            {
                yield return down ? arrNow - c : c;
                yield break;
            }
            var when = reg[Cr1] >> 5 & 3;
            if((when & 2) != 0) yield return c;
            if((when & 1) != 0 && !(when == 3 && (c == 0 || c == arrNow))) yield return (2L * arrNow - c) % Period;
        }

        private Int128 Matches(int i, Int128 after, Int128 to) =>
            Places(i).Aggregate((Int128)0, (n, p) => n + Floor(Started(to) - p, Period) - Floor(Started(after) - p, Period));

        private static Int128 Started(Int128 n) => n < 0 ? -1 : n;      // a counter above ARR meets nothing until it has come round

        private void Due()
        {
            busy = true;
            try
            {
                while(true)                 // one step at a time where somebody waits: never past one unseen
                {
                    var at = from + Steps(Time);
                    var next = Ticking ? Next() : null;
                    if(next == null || next > at)
                    {
                        Pass(at);
                        break;
                    }
                    Happens(next.Value);
                }
            }
            finally
            {
                busy = false;
            }
            Settle();
        }

        private void Happens(Int128 step)
        {
            var was = position;
            var ends = (reg[Cr1] & UdisBit) == 0 && Ends(step) > Ends(was);
            var before = repetitions;
            Pass(step);
            for(var i = 0; i < Channels; i++)
            {
                if(!IsInput(i) && Matches(i, was, step) > 0)
                {
                    Requests(i);
                }
            }
            if(ends && before == 0)
            {
                // the exact moment of this step: what comes after it isn't off by the part of a nanosecond that the event came late
                var ticks = (step - from) * Divided + rest;
                since += (ulong)(ticks / clock);
                rest = (ulong)(ticks % clock);
                var low = step % Period == 0;
                Activate();
                from = position = !Centered || low ? 0 : arrNow;
                if((reg[Cr1] & OpmBit) != 0)
                {
                    reg[Cr1] &= ~EnableBit;
                    if(MasterMode == 1) TRGO.Set(false);
                }
                Tell(true);
            }
            Levels();
        }

        // An update event makes the preloaded registers active, then tells whoever is to know. flag: also by its flag and by DMA.
        private void Activate()
        {
            arrNow = reg[Arr];
            pscNow = reg[Psc];
            rcrNow = reg[Rcr];
            repetitions = rcrNow;
            for(var i = 0; i < Channels; i++)
            {
                if(!IsInput(i)) ccrNow[i] = reg[Ccr1 + i];
            }
        }

        private void Tell(bool flag)
        {
            if(MasterMode == 2)
            {
                TRGO.Blink();
            }
            if(!flag)
            {
                return;
            }
            flags |= 1;
            if((reg[Dier] & 1 << 8) != 0)
            {
                Ask(UpdateDma);
            }
            if((reg[Cr2] & 1 << 3) != 0)
            {
                for(var i = 0; i < Channels; i++)
                {
                    if((reg[Dier] & 1 << 9 + i) != 0) Ask(ChannelDma(i));
                }
            }
        }

        // ---- channels
        private void Meet(int i, Int128 times)
        {
            switch(Mode(i))
            {
            case 1:
                matched[i] = true;
                break;
            case 2:
                matched[i] = false;
                break;
            case 3:
                matched[i] ^= times % 2 != 0;
                break;
            }
        }

        private void Matched(int i)
        {
            flags |= 2u << i;
            Requests(i);
        }

        private void Requests(int i)
        {
            if((reg[Dier] & 1 << 9 + i) != 0 && (reg[Cr2] & 1 << 3) == 0)
            {
                Ask(ChannelDma(i));
            }
            if(i == 0 && MasterMode == 3)
            {
                TRGO.Blink();
            }
        }

        private void Ask(GPIO request)
        {
            burst = 0;
            lastRequest = request;
            request.Blink();
        }

        // OCxREF as it stands at this step.
        private bool Reference(int i)
        {
            switch(Mode(i))
            {
            case 4:
                return false;
            case 5:
                return true;
            case 6:
            case 7:
                var c = Count;
                return (GoingDown ? c <= ccrNow[i] : c < ccrNow[i]) == (Mode(i) == 6);
            default:
                return matched[i];
            }
        }

        private void Levels()
        {
            for(var i = 0; i < Channels; i++)
            {
                if(IsInput(i))
                {
                    continue;
                }
                var on = (ccerNow >> 4 * i & 1) != 0 && Driven;
                if(on && Mode(i) >= 6 && ccrNow[i] > 0 && ccrNow[i] <= arrNow && Ticking && !Shown)
                {
                    continue;
                }
                Connections[i].Set(on && Reference(i) ^ (ccerNow >> 4 * i + 1 & 1) != 0);
            }
            if(MasterMode >= 4)
            {
                TRGO.Set(Reference((int)MasterMode - 4));
            }
        }

        // Whether a waveform is slow enough for its edges to leave the timer.
        private bool Shown => edgesUpToHz == 0 || clock / (pscNow + 1) <= (ulong)Period * edgesUpToHz;

        private bool Driven => !mainOutput || (reg[Bdtr] & MoeBit) != 0;

        private bool IsInput(int i) => Selection(i) != 0;

        private uint Selection(int i) => Half(i) & 3;

        private uint Mode(int i) => Half(i) >> 4 & 7;

        private bool Preloads(int i) => (Half(i) & 8) != 0;

        private uint Half(int i) => (i < 2 ? ccmr1Now : ccmr2Now) >> (i % 2) * 8 & 0xFF;

        private uint MasterMode => reg[Cr2] >> 4 & 7;

        private uint SlaveMode => reg[Smcr] & 7;

        private bool Commutated => mainOutput && (reg[Cr2] & 1) != 0;

        private void Commutate()
        {
            ccerNow = reg[Ccer];
            ccmr1Now = reg[Ccmr1];
            ccmr2Now = reg[Ccmr2];
            flags |= 1 << 5;
            if((reg[Dier] & 1 << 13) != 0) Ask(CommutationDma);
        }

        // ---- inputs
        public void OnGPIO(int number, bool value)
        {
            if(number == ResetInput)
            {
                if(value) Reset();
                return;
            }
            if(number >= FirstTrigger && number < FirstTrigger + Channels)
            {
                triggers[number - FirstTrigger] = value;
                Now();
                if((reg[Smcr] >> 4 & 7) == number - FirstTrigger)
                {
                    TriggerEdge(value);
                }
                Settle();
                return;
            }
            if(number < 0 || number >= Channels || levels[number] == value)
            {
                return;
            }
            if(!IsInput(number) && SlaveMode == 0 && !(number < 2 && IsInput(number ^ 1)) && !(number >= 2 && IsInput(number ^ 1)))
            {
                levels[number] = value;     // nothing looks at this pin
                return;
            }
            Now();
            var before = Inputs();
            levels[number] = value;
            var after = Inputs();
            if(SlaveMode >= 1 && SlaveMode <= 3)
            {
                Encoder(number, value);
            }
            for(var i = 0; i < Channels; i++)
            {
                var source = Selection(i) == 2 ? i ^ 1 : i;
                if((Selection(i) == 1 || Selection(i) == 2) && before[source] != after[source] && Takes(i, after[source]))
                {
                    if(++edges[i] >= 1 << (int)(Half(i) >> 2 & 3))
                    {
                        edges[i] = 0;
                        if((ccerNow >> 4 * i & 1) != 0) Capture(i);
                    }
                }
            }
            var select = reg[Smcr] >> 4 & 7;
            if(select == 4 && before[0] != after[0])
            {
                TriggerEdge(true);          // TI1F_ED: a pulse for each edge
                TriggerEdge(false);
            }
            else if((select == 5 || select == 6) && before[select - 5] != after[select - 5])
            {
                TriggerEdge(after[select - 5] ^ (ccerNow >> 4 * ((int)select - 5) + 1 & 1) != 0);
            }
            Settle();
        }

        private bool[] Inputs() => new[] { (reg[Cr2] & 1 << 7) != 0 ? levels[0] ^ levels[1] ^ levels[2] : levels[0], levels[1], levels[2], levels[3] };

        // Whether channel i captures on an edge to this level: CCxNP and CCxP, 00 rising, 01 falling, 11 both.
        private bool Takes(int i, bool rises)
        {
            var polarity = ccerNow >> 4 * i + 1 & 5;
            return polarity == 5 || rises == (polarity == 0);
        }

        private void Capture(int i)
        {
            reg[Ccr1 + i] = Count;
            if((flags & 2u << i) != 0 && (reg[Dier] & 1 << 9 + i) == 0)
            {
                flags |= 1u << 9 + i;
            }
            flags |= 2u << i;
            Requests(i);
        }

        private bool TriggerLevel()
        {
            var select = reg[Smcr] >> 4 & 7;
            return select < 4 ? triggers[select] : select < 7 && select > 4 && Inputs()[select - 5] ^ (ccerNow >> 4 * ((int)select - 5) + 1 & 1) != 0;
        }

        private void TriggerEdge(bool value)
        {
            if(SlaveMode == Gated)
            {
                var count = Count;
                heading = GoingDown;
                gate = value;
                Hold(count);
                flags |= 1 << 6;            // in this mode both edges set it
                return;
            }
            if(!value)
            {
                return;
            }
            if(SlaveMode == External)
            {
                if((reg[Cr1] & EnableBit) != 0 && ++prescaled > pscNow)
                {
                    prescaled = 0;
                    Step(!down);
                }
                return;
            }
            for(var i = 0; i < Channels; i++)
            {
                if(Selection(i) == 3 && (ccerNow >> 4 * i & 1) != 0) Capture(i);
            }
            if((reg[Cr2] & 1 << 2) != 0 && Commutated)
            {
                Commutate();
            }
            if(SlaveMode == 0)
            {
                return;
            }
            Triggered();
            if(SlaveMode == ResetMode)
            {
                Restart();
            }
            else if(SlaveMode == Trigger && (reg[Cr1] & EnableBit) == 0)
            {
                var count = Count;
                heading = GoingDown;
                reg[Cr1] |= EnableBit;
                Hold(count);
                if(MasterMode == 1) TRGO.Set(true);
            }
        }

        private void Triggered()
        {
            flags |= 1 << 6;
            if((reg[Dier] & 1 << 14) != 0)
            {
                Ask(TriggerDma);
            }
        }

        private void Encoder(int input, bool value)
        {
            if((reg[Cr1] & EnableBit) == 0 || input > 1 || SlaveMode == (input == 0 ? 2 : 1) && SlaveMode != 3)
            {
                return;
            }
            bool Seen(int i) => levels[i] ^ (ccerNow >> 4 * i + 1 & 1) != 0;
            // TI1 rising with TI2 low, or falling with it high, is up (the table "counting direction versus encoder signals")
            Step(input == 0 ? Seen(0) != Seen(1) : Seen(0) == Seen(1));
        }

        // One step of a counter that counts edges.
        private void Step(bool up)
        {
            var count = Count;
            var ends = up ? count >= arrNow : count == 0;
            down = !up;
            var next = ends ? (up ? 0 : arrNow) : up ? count + 1 : count - 1;
            if(ends && (reg[Cr1] & UdisBit) == 0)
            {
                Activate();
                Tell(true);
            }
            Hold(next);
            for(var i = 0; i < Channels; i++)
            {
                if(!IsInput(i) && ccrNow[i] == next)
                {
                    Meet(i, 1);
                    Matched(i);
                }
            }
        }

        // ---- what comes next
        private Int128? Next()
        {
            Int128? next = null;
            void Offer(Int128 n)
            {
                if(next == null || n < next) next = n;
            }
            var shown = Shown;
            var wave = false;
            for(var i = 0; i < Channels; i++)
            {
                if(IsInput(i))
                {
                    continue;
                }
                var seen = shown && (ccerNow >> 4 * i & 1) != 0 && Connections[i].IsConnected && Driven || MasterMode == 4 + i && TRGO.IsConnected;
                wave |= seen && Mode(i) >= 6;
                if(((reg[Dier] >> i) & (2 | 1 << 9)) != 0 || i == 0 && MasterMode == 3 && TRGO.IsConnected || seen && Mode(i) != 0 && Mode(i) < 4)
                {
                    foreach(var p in Places(i)) Offer(After(p));
                }
                if(seen && Mode(i) >= 6 && ccrNow[i] <= arrNow)
                {
                    long c = ccrNow[i];
                    if(!Centered) Offer(After(down ? arrNow - c : c));
                    else
                    {
                        Offer(After(c));
                        Offer(After((2L * arrNow - c) % Period));
                    }
                }
            }
            var active = reg[Arr] != arrNow || reg[Psc] != pscNow || reg[Rcr] != rcrNow;
            for(var i = 0; i < Channels && !active; i++)
            {
                active = !IsInput(i) && reg[Ccr1 + i] != ccrNow[i];
            }
            if((reg[Cr1] & UdisBit) == 0 && (active || wave || (reg[Dier] & (1 | 1 << 8)) != 0 || (reg[Cr1] & OpmBit) != 0
                || MasterMode == 2 && TRGO.IsConnected || (reg[Cr2] & 1 << 3) != 0))
            {
                var end = Centered ? Math.Max(1, (long)arrNow) : Period;
                // every end counts the repetitions down; only the last of them does something, unless a waveform is shown
                Offer((Ends(position) + 1 + (wave ? 0 : repetitions)) * end);
            }
            else if(wave)
            {
                Offer((Floor(position, Period) + 1) * Period);
            }
            return next;
        }

        // The first step after this one at place p of a period.
        private Int128 After(long p) => (Floor(Started(position) - p, Period) + 1) * Period + p;

        // Interrupt lines, levels and the next event, after anything has changed.
        private void Settle()
        {
            if(busy)
            {
                return;
            }
            Interrupts();
            Levels();
            var next = Ticking ? Next() : null;
            ulong wait = 0;
            if(next != null)
            {
                var ticks = (next.Value - from) * Divided + rest;
                var at = (Int128)since + (ticks + clock - 1) / clock;
                var left = at - Time;
                wait = left < 1 ? 1 : left > long.MaxValue ? long.MaxValue : (ulong)left;
            }
            if(next == null && !armed)
            {
                return;
            }
            armed = next != null;
            machine.ClockSource.ExchangeClockEntryWith(Due, e => e.With(period: armed ? wait : ulong.MaxValue, value: 0, enabled: armed));
            if(EmulationManager.Instance.CurrentEmulation.TryGetExecutionContext(out _, out var cpu))
            {
                (cpu as IControllableCPU)?.RequestReturn();
            }
        }

        private void Interrupts()
        {
            var on = flags & reg[Dier];
            UpdateInterrupt.Set((on & 1) != 0);
            CaptureCompareInterrupt.Set((on & 0x1E) != 0);
            CommutationInterrupt.Set((on & 1 << 5) != 0);
            TriggerInterrupt.Set((on & 1 << 6) != 0);
            BreakInterrupt.Set((on & 1 << 7) != 0);
            IRQ.Set((on & 0xFF) != 0);
        }

        // ---- the rest of a peripheral
        public ulong Frequency
        {
            get => clock;
            set
            {
                if(value == clock || value == 0)
                {
                    return;
                }
                Now();
                var count = Count;
                heading = GoingDown;
                clock = value;
                Hold(count);
                Settle();
            }
        }

        public void Register(IGPIOReceiver peripheral, NumberRegistrationPoint<int> registrationPoint) =>
            machine.RegisterAsAChildOf(this, peripheral, registrationPoint);

        public void Register(IGPIOReceiver peripheral, NullRegistrationPoint registrationPoint) =>
            machine.RegisterAsAChildOf(this, peripheral, registrationPoint);

        public void Unregister(IGPIOReceiver peripheral) => machine.UnregisterAsAChildOf(this, peripheral);

        public long Size => 0x400;

        [DefaultInterrupt]
        public GPIO IRQ { get; } = new GPIO();
        public GPIO BreakInterrupt { get; } = new GPIO();
        public GPIO UpdateInterrupt { get; } = new GPIO();
        public GPIO TriggerInterrupt { get; } = new GPIO();
        public GPIO CommutationInterrupt { get; } = new GPIO();
        public GPIO CaptureCompareInterrupt { get; } = new GPIO();
        public GPIO UpdateDma { get; } = new GPIO();
        public GPIO TriggerDma { get; } = new GPIO();
        public GPIO CommutationDma { get; } = new GPIO();
        public GPIO Channel1Dma { get; } = new GPIO();
        public GPIO Channel2Dma { get; } = new GPIO();
        public GPIO Channel3Dma { get; } = new GPIO();
        public GPIO Channel4Dma { get; } = new GPIO();
        public GPIO TRGO { get; } = new GPIO();
        public IReadOnlyDictionary<int, IGPIO> Connections { get; }

        private GPIO ChannelDma(int i) => i == 0 ? Channel1Dma : i == 1 ? Channel2Dma : i == 2 ? Channel3Dma : Channel4Dma;

        private ulong clock;
        private ulong since;            // ns
        private ulong rest;             // and the part of one, in 1/clock
        private Int128 from;
        private Int128 position;        // the last step that has been dealt with
        private uint arrNow, pscNow, rcrNow, repetitions, flags, burst, prescaled;
        private uint ccerNow, ccmr1Now, ccmr2Now;
        private bool down, heading, gate, busy, armed;       // heading: which way a centre-aligned counter goes when it is held
        private GPIO lastRequest;
        private readonly uint[] reg = new uint[27];
        private readonly uint[] ccrNow = new uint[Channels];
        private readonly bool[] matched = new bool[Channels];       // OCxREF of the modes that a match changes
        private readonly bool[] levels = new bool[Channels];
        private readonly bool[] triggers = new bool[Channels];
        private readonly int[] edges = new int[Channels];
        private readonly IMachine machine;
        private readonly bool mainOutput;
        private readonly uint widest, edgesUpToHz;

        private const int Channels = 4, FirstTrigger = 16, ResetInput = 255;
        private const ulong Nanoseconds = 1000000000;

        private enum Registers          // their names, for who looks at the chip
        {
            Control1 = 0x00, Control2 = 0x04, SlaveModeControl = 0x08, DmaOrInterruptEnable = 0x0C, Status = 0x10, EventGeneration = 0x14,
            CaptureOrCompareMode1 = 0x18, CaptureOrCompareMode2 = 0x1C, CaptureOrCompareEnable = 0x20, Counter = 0x24, Prescaler = 0x28, AutoReload = 0x2C,
            RepetitionCounter = 0x30, CaptureOrCompare1 = 0x34, CaptureOrCompare2 = 0x38, CaptureOrCompare3 = 0x3C, CaptureOrCompare4 = 0x40,
            BreakAndDeadTime = 0x44, DmaControl = 0x48, DmaAddressForFullTransfer = 0x4C
        }

        private const int Cr1 = 0, Cr2 = 1, Smcr = 2, Dier = 3, Sr = 4, Egr = 5, Ccmr1 = 6, Ccmr2 = 7, Ccer = 8, Cnt = 9, Psc = 10, Arr = 11,
            Rcr = 12, Ccr1 = 13, Bdtr = 17, Dcr = 18, Dmar = 19;
        private const uint EnableBit = 1, UdisBit = 2, UrsBit = 4, OpmBit = 8, DirBit = 16, CenterBits = 0x60, ArpeBit = 0x80, AoeBit = 1 << 14, MoeBit = 1 << 15;
        private const uint ResetMode = 4, Gated = 5, Trigger = 6, External = 7;
    }
}

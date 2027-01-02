//
// SPI master of Nordic's chips, both register sets: SPIM and SPI. Product specification nRF52840 v1.11, chapters SPIM and SPI.
//
using System;
using System.Collections.Generic;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.SPI;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public abstract class NrfSpiBase : NrfSerialFunction
    {
        protected NrfSpiBase(IMachine machine, IPeripheral owner, string data, string block, GPIO irq, Func<ISPIPeripheral> partner) : base(machine, owner, data, block, irq)
        {
            this.partner = partner;
        }

        protected ulong ByteTime
        {
            get
            {
                if(regs.Has("PRESCALER"))
                {
                    return (ulong)(8e6 * Math.Max(1, regs.Reg("PRESCALER").Value) / regs.Option("mhz", 16));
                }
                var f = regs.Reg("FREQUENCY").Value;
                return (ulong)(8e12 / (f == 0x0A000000 ? 16e6 : f == 0x14000000 ? 32e6 : Rate("FREQUENCY")));
            }
        }

        // one byte each way; with nothing there, the input pin has the level it has
        protected byte Swap(byte b)
        {
            Sent?.Add(b);
            var there = partner() ?? BoardmanNrfWires.Spi(NrfPins.Of(chip), NrfPins.Number(regs.Reg("PSEL.SCK")), NrfPins.Number(regs.Reg("PSEL.MOSI")), NrfPins.Number(regs.Reg("PSEL.MISO")));
            if(there != null)
            {
                return there.Transmit(b);
            }
            var pin = NrfPins.Number(regs.Reg("PSEL.MISO"));
            if(NrfPins.Of(chip).Wired(NrfPins.Number(regs.Reg("PSEL.MOSI")), pin))
            {
                return b;
            }
            return (byte)(pin >= 0 && NrfPins.Of(chip).Level(pin) ? 0xFF : 0);
        }

        public List<byte> Sent;                  // for tests: every byte on MOSI
        protected readonly Func<ISPIPeripheral> partner;
    }

    public class NrfSpim : NrfSpiBase
    {
        public NrfSpim(IMachine machine, IPeripheral owner, string data, string block, GPIO irq, Func<ISPIPeripheral> partner) : base(machine, owner, data, block, irq, partner)
        {
            regs.On("START", () =>
            {
                if(enabled && !busy)
                {
                    Begin();
                }
            });
            regs.On("STOP", () =>
            {
                if(!enabled)
                {
                    return;
                }
                if(!busy)
                {
                    Later(NrfChip.Tick16M, () => regs.Event("STOPPED"));
                    return;
                }
                var done = Math.Min(all, suspended ? doneBefore : doneBefore + (int)((chip.Now - begun + ByteTime - 1) / ByteTime));     // the byte on the way is finished
                var at = suspended ? chip.Now : begun + (ulong)(done - doneBefore) * ByteTime;
                run++;
                var mine = run;
                regs.At(Math.Max(at, chip.Now), () =>
                {
                    if(mine != run)
                    {
                        return;
                    }
                    Exchange(done);
                    // the ends that haven't come yet come now, though the buffers aren't done
                    if(!sentAll)
                    {
                        End(Math.Min(done, tx.Count), true);
                    }
                    if(!gotAll)
                    {
                        End(Math.Min(done, rx.Count), false);
                    }
                    busy = suspended = false;
                    regs.Event("END");
                    regs.Event("STOPPED");
                });
            });
            regs.On("SUSPEND", () =>
            {
                if(busy && !suspended)
                {
                    doneBefore = Math.Min(all, doneBefore + (int)((chip.Now - begun + ByteTime - 1) / ByteTime));
                    suspended = true;
                    run++;
                }
            });
            regs.On("RESUME", () =>
            {
                if(busy && suspended)
                {
                    suspended = false;
                    begun = chip.Now;
                    Plan();
                }
            });
        }

        private void Begin()
        {
            busy = true;
            suspended = sentAll = gotAll = false;
            tx = Latch("TXD");
            rx = Latch("RXD");
            all = Math.Max(tx.Count, rx.Count);
            doneBefore = moved = 0;
            begun = chip.Now;
            Later(NrfChip.Tick16M, () => regs.Event("STARTED"));
            Plan();
        }

        private void Plan()
        {
            void When(int n, Action act)
            {
                if(n >= doneBefore)
                {
                    Later((ulong)(n - doneBefore) * ByteTime + 2 * NrfChip.Tick16M, act);
                }
            }
            var first = Math.Min(tx.Count, rx.Count);
            if(first < all)
            {
                When(first, () => End(first, tx.Count == first));
            }
            When(all, () =>
            {
                Exchange(all);
                if(tx.Count == all)
                {
                    End(all, true);
                }
                if(rx.Count == all)
                {
                    End(all, false);
                }
                busy = false;
                regs.Event("END");
            });
        }

        private void End(int n, bool sending)
        {
            Exchange(n);
            sentAll |= sending;
            gotAll |= !sending;
            regs.Reg(sending ? "TXD.AMOUNT" : "RXD.AMOUNT").Value = (uint)n;
            regs.Event(sending ? "ENDTX" : "ENDRX");
        }

        private void Exchange(int until)
        {
            if(until <= moved)
            {
                return;
            }
            var over = (byte)regs.Reg("ORC").Value;
            var from = moved;
            var n = until - from;
            var send = from < tx.Count ? machine.SystemBus.ReadBytes(tx.At + (ulong)from, Math.Min(n, tx.Count - from)) : new byte[0];
            var back = new byte[n];
            for(var i = 0; i < n; i++)
            {
                back[i] = Swap(i < send.Length ? send[i] : over);
            }
            var keep = Math.Min(n, rx.Count - from);
            if(keep > 0)
            {
                machine.SystemBus.WriteBytes(back.Take(keep).ToArray(), rx.At + (ulong)from);
            }
            moved = until;
        }

        public override void Enable(bool on)
        {
            base.Enable(on);
            busy = suspended = false;
        }

        private bool busy, suspended, sentAll, gotAll;
        private (uint At, int Count) tx, rx;
        private int all, moved, doneBefore;
        private ulong begun;
    }

    public class NrfSpi : NrfSpiBase
    {
        public NrfSpi(IMachine machine, IPeripheral owner, string data, string block, GPIO irq, Func<ISPIPeripheral> partner) : base(machine, owner, data, block, irq, partner)
        {
            regs.Reg("TXD").OnWrite = (_, v) =>
            {
                if(enabled && queue.Count < 2)
                {
                    queue.Enqueue((byte)v);
                    Next();
                }
            };
            regs.Reg("RXD").OnRead = () =>
            {
                if(got.Count > 0)
                {
                    regs.Reg("RXD").Value = got.Dequeue();
                    if(got.Count > 0)
                    {
                        Later(NrfChip.Tick16M, () => regs.Event("READY"));
                    }
                }
                return regs.Reg("RXD").Value;
            };
        }

        private void Next()
        {
            if(busy || queue.Count == 0)
            {
                return;
            }
            busy = true;
            var b = queue.Dequeue();
            Later(ByteTime, () =>
            {
                busy = false;
                got.Enqueue(Swap(b));
                while(got.Count > 2)
                {
                    got.Dequeue();
                }
                regs.Event("READY");
                Next();
            });
        }

        public override void Enable(bool on)
        {
            base.Enable(on);
            busy = false;
            queue.Clear();
            got.Clear();
        }

        private bool busy;
        private readonly Queue<byte> queue = new Queue<byte>(), got = new Queue<byte>();
    }
}
